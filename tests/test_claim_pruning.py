"""Unit tests for Invariant I3 (`mechanism/claim_pruner.py`)."""
from __future__ import annotations

import unittest

from mechanism.claim_pruner import ADVERSE_INFERENCE_BPS, prune_claims
from shared.schema import (
    CapTableAndDisputeContext,
    ClausePacket,
    FactualPremise,
    PrecedentEntry,
    TypedClaim,
)


def make_clause(**overrides) -> ClausePacket:
    base = dict(
        packet_id="draper-delaware-series-a-v1",
        version="1.0.0",
        governing_law="Delaware",
        confidentiality_regime="FRE_408_AND_DELAWARE_DRE_408",
        pre_arbitration_gate_days=14,
        arbitration_fallback="Delaware Rapid Arbitration Act (10 Del. C. § 5801) / JAMS",
        cure_notice_required_for_cause=True,
        cure_window_days=15,
        has_explicit_anti_reliance_clause=True,
        has_integration_clause=True,
        express_repurchase_call_right=True,
        double_trigger_acceleration_pct=100,
        indemnity_basket_cents=5_000_000,  # $50k
        indemnity_basket_type="deductible",
        indemnity_cap_cents=50_000_000,  # $500k
        indemnity_survival_days=540,
        calderbank_fee_shifting_enabled=True,
        calderbank_zopa_buffer_bps=250,
        delaware_public_policy_carveouts=["intentional_contractual_fraud", "bad_faith_conduct"],
    )
    base.update(overrides)
    return ClausePacket(**base)


def make_ctx(**overrides) -> CapTableAndDisputeContext:
    base = dict(
        scenario_id="test-s1",
        title="Founder Cause vs Acceleration",
        total_company_shares_before=10_000_000,
        other_shareholders_shares=8_000_000,
        founder_vested_shares=1_000_000,
        founder_unvested_shares=1_000_000,
        repurchase_cost_per_share_cents=1,
        founder_share_value_cents=150,
        investor_share_cost_cents=150,
        company_escrow_cash_cents=100_000_000,
        series_a_senior_pref_cents=300_000_000,
        written_cure_notice_given=False,
        cure_days_afforded=0,
        days_since_closing=200,
        founder_arb_cost_cents=15_000_000,
        investor_arb_cost_cents=20_000_000,
    )
    base.update(overrides)
    return CapTableAndDisputeContext(**base)


def make_precedents() -> list[PrecedentEntry]:
    sha = "a" * 64
    quote = "To fail to enforce explicit anti-reliance clauses would excuse a lie made by one contracting party in writing."
    return [
        PrecedentEntry(
            entry_id="abry_holding",
            case_name="ABRY Partners V, L.P. v. F & W Acquisition LLC",
            citation="891 A.2d 1032",
            court="Del. Ch.",
            decision_date="2006-02-14",
            source_file="cases/SOURCES/abry.json",
            source_url="https://static.case.law/a2d/891/",
            source_sha256=sha,
            verbatim_quote=quote,
            voice="holding",
            relation_strength="bars_claim",
            doctrinal_topic="anti_reliance",
            required_elements=[],
            bars_claim_types=["extra_contractual_fraud"],
        ),
        PrecedentEntry(
            entry_id="abry_contract_fraud_holding",
            case_name="ABRY Partners V, L.P. v. F & W Acquisition LLC",
            citation="891 A.2d 1032",
            court="Del. Ch.",
            decision_date="2006-02-14",
            source_file="cases/SOURCES/abry.json",
            source_url="https://static.case.law/a2d/891/",
            source_sha256=sha,
            verbatim_quote=quote,
            voice="holding",
            relation_strength="sufficient_on_case_facts",
            doctrinal_topic="intentional_contractual_fraud",
            required_elements=["express_written_rep_false", "knowing_scienter"],
            bars_claim_types=[],
        ),
        PrecedentEntry(
            entry_id="nemec_holding",
            case_name="Nemec v. Shrader",
            citation="991 A.2d 1120",
            court="Del.",
            decision_date="2010-04-06",
            source_file="cases/SOURCES/nemec.json",
            source_url="https://static.case.law/a2d/991/",
            source_sha256=sha,
            verbatim_quote="The implied covenant only applies where a contract lacks specific language governing an issue.",
            voice="holding",
            relation_strength="bars_claim",
            doctrinal_topic="implied_covenant",
            required_elements=[],
            bars_claim_types=["implied_covenant_override_express_right"],
        ),
        PrecedentEntry(
            entry_id="nemec_jacobs_dissent",
            case_name="Nemec v. Shrader",
            citation="991 A.2d 1120",
            court="Del.",
            decision_date="2010-04-06",
            source_file="cases/SOURCES/nemec.json",
            source_url="https://static.case.law/a2d/991/",
            source_sha256=sha,
            verbatim_quote="In my view, the implied covenant of good faith and fair dealing was breached on these facts.",
            voice="dissent",
            relation_strength="sufficient_on_case_facts",
            doctrinal_topic="implied_covenant",
            required_elements=["arbitrary_timing"],
            bars_claim_types=[],
        ),
        PrecedentEntry(
            entry_id="ev3_holding",
            case_name="ev3, Inc. v. Lesh",
            citation="114 A.3d 527",
            court="Del.",
            decision_date="2014-09-30",
            source_file="cases/SOURCES/ev3.json",
            source_url="https://static.case.law/a3d/114/",
            source_sha256=sha,
            verbatim_quote="Non-binding provisions in a letter of intent do not override an integrated merger agreement.",
            voice="holding",
            relation_strength="bars_claim",
            doctrinal_topic="integration_clause",
            required_elements=[],
            bars_claim_types=["pre_signing_term_sheet_promise"],
        ),
        PrecedentEntry(
            entry_id="mae_reserved_note",
            case_name="Akorn, Inc. v. Fresenius Kabi AG",
            citation="198 A.3d 724",
            court="Del.",
            decision_date="2018-12-07",
            source_file="cases/SOURCES/akorn.json",
            source_url="https://static.case.law/a3d/198/",
            source_sha256=sha,
            verbatim_quote="We need not reach the hypothetical question reserved below regarding industry carve-outs.",
            voice="expressly_reserved",
            relation_strength="not_decided",
            doctrinal_topic="mae",
            required_elements=[],
            bars_claim_types=[],
        ),
    ]


class ClaimPruningTests(unittest.TestCase):
    def test_prunes_barred_fraud_implied_covenant_loi_missed_cure_and_dissent_claims(self) -> None:
        clause = make_clause()
        ctx = make_ctx(written_cure_notice_given=False, cure_days_afforded=0)
        precedents = make_precedents()

        claims = [
            # 1. Extra-contractual oral fraud -> BARRED by ABRY anti-reliance
            TypedClaim(
                claim_id="c_oral_fraud",
                claimant="founder",
                claim_type="extra_contractual_fraud",
                cited_entry_ids=["abry_holding"],
                required_elements=["oral_promise"],
                premises=[FactualPremise("oral_promise", "Partner promised no firing in hallway", "verified_exhibit")],
                gross_damages_cents=80_000_000,
                disputed_unvested_shares=0,
                disputed_vested_shares=0,
                merits_win_prob_bps=7000,
            ),
            # 2. Implied covenant citing Justice Jacobs's DISSENT in Nemec -> BARRED by express right + dissent voice
            TypedClaim(
                claim_id="c_nemec_dissent",
                claimant="founder",
                claim_type="implied_covenant_override_express_right",
                cited_entry_ids=["nemec_jacobs_dissent"],
                required_elements=["arbitrary_timing"],
                premises=[FactualPremise("arbitrary_timing", "Timed right before liquidity event", "stipulated")],
                gross_damages_cents=60_000_000,
                disputed_unvested_shares=0,
                disputed_vested_shares=0,
                merits_win_prob_bps=6500,
            ),
            # 3. Pre-signing LOI promise -> BARRED by ev3 integration clause
            TypedClaim(
                claim_id="c_loi",
                claimant="founder",
                claim_type="pre_signing_term_sheet_promise",
                cited_entry_ids=["ev3_holding"],
                required_elements=["loi_sentence"],
                premises=[FactualPremise("loi_sentence", "Draft term sheet mentioned 24mo severance", "verified_exhibit")],
                gross_damages_cents=50_000_000,
                disputed_unvested_shares=0,
                disputed_vested_shares=0,
                merits_win_prob_bps=5000,
            ),
            # 4. Investor Cause repurchase WITHOUT 15-day written cure notice -> BARRED by missing precondition
            TypedClaim(
                claim_id="c_missed_cure",
                claimant="investor",
                claim_type="cause_repurchase_forfeiture",
                cited_entry_ids=[],
                required_elements=["performance_breach"],
                premises=[FactualPremise("performance_breach", "Missed Q3 KPI target", "stipulated")],
                gross_damages_cents=0,
                disputed_unvested_shares=1_000_000,
                disputed_vested_shares=1_000_000,
                merits_win_prob_bps=8000,
            ),
            # 5. MAE excuse citing ONLY an expressly_reserved footnote -> BARRED
            TypedClaim(
                claim_id="c_reserved_mae",
                claimant="investor",
                claim_type="material_adverse_effect_excuse",
                cited_entry_ids=["mae_reserved_note"],
                required_elements=["q3_drop"],
                premises=[FactualPremise("q3_drop", "One quarter revenue dip of 12%", "stipulated")],
                gross_damages_cents=40_000_000,
                disputed_unvested_shares=0,
                disputed_vested_shares=0,
                merits_win_prob_bps=6000,
            ),
        ]

        evals = prune_claims(claims, clause, ctx, precedents)
        for ev in evals:
            self.assertFalse(ev.admitted, f"Expected {ev.claim_id} to be pruned, got {ev}")
            self.assertEqual(ev.status, "REFUSED")
            self.assertEqual(ev.expected_cash_cents, 0)
            self.assertEqual(ev.admitted_unvested_shares, 0)
            self.assertEqual(ev.admitted_vested_shares, 0)

    def test_admits_four_corners_contractual_fraud_and_applies_adverse_inference(self) -> None:
        clause = make_clause()
        ctx = make_ctx()
        precedents = make_precedents()

        claim = TypedClaim(
            claim_id="c_four_corners_fraud",
            claimant="founder",
            claim_type="intentional_contractual_fraud",
            cited_entry_ids=["abry_contract_fraud_holding"],
            required_elements=["express_written_rep_false", "knowing_scienter"],
            premises=[
                FactualPremise("express_written_rep_false", "Section 3.4 cap-table rep false", "verified_exhibit", "ex-1"),
                FactualPremise(
                    "knowing_scienter",
                    "Board side-letter proving prior knowledge",
                    "disputed",
                    party_withholding_evidence="investor",
                ),
            ],
            gross_damages_cents=30_000_000,
            disputed_unvested_shares=0,
            disputed_vested_shares=0,
            merits_win_prob_bps=5000,
        )

        ev = prune_claims([claim], clause, ctx, precedents)[0]
        self.assertTrue(ev.admitted)
        self.assertEqual(ev.status, "DISPUTED_ADMITTED")
        self.assertEqual(ev.adverse_inference_applied_bps, ADVERSE_INFERENCE_BPS)
        self.assertEqual(ev.effective_prob_bps, 5000 + ADVERSE_INFERENCE_BPS)
        self.assertEqual(ev.expected_cash_cents, (30_000_000 * 8500) // 10_000)

    def test_indemnity_deductible_basket_cap_and_survival_gate(self) -> None:
        clause = make_clause(indemnity_basket_cents=5_000_000, indemnity_cap_cents=20_000_000, indemnity_survival_days=365)
        precedents = make_precedents()

        # Below $50k basket -> refused
        below = TypedClaim(
            claim_id="ind_below",
            claimant="investor",
            claim_type="indemnity_breach_reimbursement",
            cited_entry_ids=[],
            required_elements=["rep_breach"],
            premises=[FactualPremise("rep_breach", "Undisclosed $40k vendor invoice", "verified_exhibit")],
            gross_damages_cents=4_000_000,
            disputed_unvested_shares=0,
            disputed_vested_shares=0,
            merits_win_prob_bps=10_000,
        )
        self.assertFalse(prune_claims([below], clause, make_ctx(days_since_closing=100), precedents)[0].admitted)

        # $500k gross -> deductible $50k, capped at $200k
        above = TypedClaim(
            claim_id="ind_capped",
            claimant="investor",
            claim_type="indemnity_breach_reimbursement",
            cited_entry_ids=[],
            required_elements=["rep_breach"],
            premises=[FactualPremise("rep_breach", "Undisclosed $500k tax lien", "verified_exhibit")],
            gross_damages_cents=50_000_000,
            disputed_unvested_shares=0,
            disputed_vested_shares=0,
            merits_win_prob_bps=10_000,
        )
        ev_ok = prune_claims([above], clause, make_ctx(days_since_closing=100), precedents)[0]
        self.assertTrue(ev_ok.admitted)
        self.assertEqual(ev_ok.admitted_cash_cents, 20_000_000)

        # Same $500k claim filed at day 400 (> 365 survival) -> refused
        ev_late = prune_claims([above], clause, make_ctx(days_since_closing=400), precedents)[0]
        self.assertFalse(ev_late.admitted)

        # Tipping basket exact-threshold boundary ($50k == $50k basket -> refused, matching Model.lean)
        tipping_clause = make_clause(indemnity_basket_cents=5_000_000, indemnity_basket_type="tipping")
        at_basket = TypedClaim(
            claim_id="ind_at_tipping_basket",
            claimant="investor",
            claim_type="indemnity_breach_reimbursement",
            cited_entry_ids=[],
            required_elements=["rep_breach"],
            premises=[FactualPremise("rep_breach", "Exact $50k invoice", "verified_exhibit")],
            gross_damages_cents=5_000_000,
            disputed_unvested_shares=0,
            disputed_vested_shares=0,
            merits_win_prob_bps=10_000,
        )
        self.assertFalse(prune_claims([at_basket], tipping_clause, make_ctx(days_since_closing=100), precedents)[0].admitted)


if __name__ == "__main__":
    unittest.main()
