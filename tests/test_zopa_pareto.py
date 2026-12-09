"""Unit tests for Invariant I5 (`mechanism/zopa_pareto.py`)."""
from __future__ import annotations

import unittest

from mechanism.claim_pruner import prune_claims
from mechanism.zopa_pareto import (
    evaluate_calderbank_rejection,
    founder_package_utility_cents,
    investor_package_utility_cents,
    solve_zopa_and_pareto,
)
from shared.schema import FactualPremise, TypedClaim
from tests.test_claim_pruning import make_clause, make_ctx, make_precedents


class ZopaParetoTests(unittest.TestCase):
    def test_bluff_invariance_and_symmetric_constant_sum_zopa(self) -> None:
        clause = make_clause()
        ctx = make_ctx(
            founder_share_value_cents=150,
            investor_share_cost_cents=150,
            founder_arb_cost_cents=15_000_000,
            investor_arb_cost_cents=20_000_000,
        )
        precedents = make_precedents()

        legit_claim = TypedClaim(
            claim_id="c_accel",
            claimant="founder",
            claim_type="wrongful_termination_acceleration",
            cited_entry_ids=[],
            required_elements=["termination_without_valid_cause"],
            premises=[FactualPremise("termination_without_valid_cause", "Fired without 15d cure notice", "stipulated")],
            gross_damages_cents=20_000_000,  # $200k severance
            disputed_unvested_shares=500_000,
            disputed_vested_shares=0,
            merits_win_prob_bps=6000,
        )
        bluff_claim = TypedClaim(
            claim_id="c_bluff_fraud",
            claimant="founder",
            claim_type="extra_contractual_fraud",
            cited_entry_ids=["abry_holding"],
            required_elements=["oral_rep"],
            premises=[FactualPremise("oral_rep", "Pre-signing coffee chat projection", "verified_exhibit")],
            gross_damages_cents=95_000_000,  # $950k bluff!
            disputed_unvested_shares=0,
            disputed_vested_shares=0,
            merits_win_prob_bps=9000,
        )

        res_clean = solve_zopa_and_pareto(ctx, clause, prune_claims([legit_claim], clause, ctx, precedents))
        res_bluffed = solve_zopa_and_pareto(
            ctx, clause, prune_claims([legit_claim, bluff_claim], clause, ctx, precedents)
        )

        # Adding a $950k barred bluff shifts ZOPA and recommended settlement by EXACT $0.00 (0 cents)
        # Note: exp_net_cash = $120k, founder_arb_cost = $150k -> raw min -$30k clamped to $0 cash floor (no investor cash claim), max = $120k + $200k = $320k
        self.assertTrue(res_clean.zopa_exists)
        self.assertEqual(res_clean.zopa_width_cents, 32_000_000)
        self.assertEqual(res_clean.zopa_min_net_cash_cents, 0)
        self.assertEqual(res_clean.zopa_max_net_cash_cents, 32_000_000)
        self.assertEqual(res_clean.zopa_min_net_cash_cents, res_bluffed.zopa_min_net_cash_cents)
        self.assertEqual(res_clean.zopa_max_net_cash_cents, res_bluffed.zopa_max_net_cash_cents)
        self.assertEqual(res_clean.recommended_package, res_bluffed.recommended_package)

        # Both parties strictly beat their post-fee arbitration BATNAs
        self.assertGreater(res_clean.recommended_founder_utility_cents, res_clean.founder_batna_utility_cents)
        self.assertGreater(res_clean.recommended_investor_utility_cents, res_clean.investor_batna_utility_cents)

    def test_asymmetric_equity_and_warrant_pareto_improvement_over_cash_midpoint(self) -> None:
        clause = make_clause()
        # Asymmetric valuations: Founder has 83(b)/QSBS low-basis conviction (values shares at $2.20 = 220c,
        # warrant extension at $4k/mo = 400_000c), while cash-tight Company values dilution cost at $1.30 (130c)
        # and warrant extension shadow cost at $1k/mo (100_000c).
        ctx = make_ctx(
            founder_share_value_cents=220,
            investor_share_cost_cents=130,
            company_escrow_cash_cents=40_000_000,
            founder_warrant_extension_value_per_month_cents=400_000,
            investor_warrant_extension_cost_per_month_cents=100_000,
            max_warrant_extension_months=24,
        )
        precedents = make_precedents()
        claim = TypedClaim(
            claim_id="c_accel",
            claimant="founder",
            claim_type="wrongful_termination_acceleration",
            cited_entry_ids=[],
            required_elements=["no_cause"],
            premises=[FactualPremise("no_cause", "No written cure notice delivered", "stipulated")],
            gross_damages_cents=25_000_000,
            disputed_unvested_shares=400_000,
            disputed_vested_shares=0,
            merits_win_prob_bps=5000,
        )

        res = solve_zopa_and_pareto(ctx, clause, prune_claims([claim], clause, ctx, precedents))
        self.assertTrue(res.zopa_exists)
        self.assertTrue(res.pareto_strictly_dominates_midpoint)
        # Cash-floor-respecting ($0 founder out-of-pocket cash) equity + 24mo warrant package adds +$162,000 pure Pareto gain!
        self.assertEqual(res.pareto_joint_gain_over_midpoint_cents, 16_200_000)
        self.assertGreaterEqual(res.recommended_founder_utility_cents, res.cash_midpoint_founder_utility_cents)
        self.assertGreaterEqual(res.recommended_investor_utility_cents, res.cash_midpoint_investor_utility_cents)

        # Conservation check matching Model.lean
        pkg = res.recommended_package
        self.assertEqual(
            ctx.other_shareholders_shares
            + pkg.founder_vested_shares_retained
            + pkg.founder_unvested_shares_accelerated
            + pkg.treasury_returned_shares,
            ctx.total_company_shares_before,
        )
        self.assertEqual(founder_package_utility_cents(ctx, pkg), res.recommended_founder_utility_cents)
        self.assertEqual(investor_package_utility_cents(ctx, pkg), res.recommended_investor_utility_cents)

    def test_calderbank_fee_shifting_punishes_unprofitable_holdout_and_respects_carveout(self) -> None:
        clause = make_clause(calderbank_fee_shifting_enabled=True, calderbank_zopa_buffer_bps=250)
        ctx = make_ctx(founder_arb_cost_cents=15_000_000, investor_arb_cost_cents=20_000_000)

        # Founder rejects a $1.80M verified ZOPA offer and recovers $1.85M gross in arbitration ($1.70M net of own $150k fees)
        out = evaluate_calderbank_rejection(
            ctx=ctx,
            clause=clause,
            rejecting_party="founder",
            offered_utility_cents=180_000_000,
            realized_pre_fee_arbitration_utility_cents=185_000_000,
        )
        self.assertTrue(out["fee_shifted"])
        self.assertEqual(out["shifted_counterparty_fee_cents"], 20_000_000)
        self.assertTrue(out["strictly_worse_than_accepting_offer"])

        # Public-policy carve-out disables fee shifting
        carved = evaluate_calderbank_rejection(
            ctx=ctx,
            clause=clause,
            rejecting_party="founder",
            offered_utility_cents=180_000_000,
            realized_pre_fee_arbitration_utility_cents=185_000_000,
            bad_faith_or_public_policy_carveout=True,
        )
        self.assertFalse(carved["fee_shifted"])


if __name__ == "__main__":
    unittest.main()
