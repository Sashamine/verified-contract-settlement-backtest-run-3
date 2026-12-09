"""Unit tests for binding A-vs.-B preference elicitation and sealed double-auction clearing."""
from __future__ import annotations

import random
import unittest

from mechanism.elicitation import (
    DisputeOpportunity,
    binary_choice_elicit_value,
    binding_choice_double_auction,
    max_theoretical_surplus_cents,
    naive_direct_report_nash,
    truthful_binary_choices,
)


class ElicitationMechanismTests(unittest.TestCase):
    def test_binary_choice_elicit_bounds_accuracy(self) -> None:
        for val in (60, 120, 200, 350):
            ch = truthful_binary_choices(50, 400, val, steps=3)
            est = binary_choice_elicit_value(50, 400, ch)
            # 3 steps -> bin width 350/8 = 43.75 -> max midpoint error <= 22 cents
            self.assertLessEqual(abs(est - val), 23)

    def test_truthful_binding_choice_captures_high_surplus(self) -> None:
        opp = DisputeOpportunity(
            case_id="T1",
            domain_label="venture_exit",
            buyout_shares=80_000,
            share_anchor_low_cents=50,
            share_anchor_high_cents=400,
            true_founder_share_val_cents=60,
            true_investor_share_val_cents=350,
            earnout_face_cents=200_000_00,
            true_founder_prob_bps=7000,
            true_investor_prob_bps=3000,
            timing_principal_cents=250_000_00,
            true_founder_rate_bps=500,
            true_investor_rate_bps=1800,
        )
        out = binding_choice_double_auction(
            opp,
            truthful_binary_choices(50, 400, 60),
            truthful_binary_choices(50, 400, 350),
            truthful_binary_choices(1000, 9000, 7000),
            truthful_binary_choices(1000, 9000, 3000),
            truthful_binary_choices(200, 2500, 500),
            truthful_binary_choices(200, 2500, 1800),
        )
        self.assertTrue(out.buyout_executed)
        self.assertTrue(out.earnout_executed)
        self.assertTrue(out.installments_executed)
        self.assertEqual(out.true_joint_surplus_cents, max_theoretical_surplus_cents(opp))
        self.assertGreater(out.true_founder_gain_cents, 0)
        self.assertGreater(out.true_investor_gain_cents, 0)

    def test_aggressive_bluffing_cancels_trade_and_hurts_bluffer(self) -> None:
        opp = DisputeOpportunity(
            case_id="T2",
            domain_label="venture_exit",
            buyout_shares=80_000,
            share_anchor_low_cents=50,
            share_anchor_high_cents=400,
            true_founder_share_val_cents=60,
            true_investor_share_val_cents=350,
            earnout_face_cents=200_000_00,
            true_founder_prob_bps=7000,
            true_investor_prob_bps=3000,
            timing_principal_cents=250_000_00,
            true_founder_rate_bps=500,
            true_investor_rate_bps=1800,
        )
        truthful = binding_choice_double_auction(
            opp,
            truthful_binary_choices(50, 400, 60),
            truthful_binary_choices(50, 400, 350),
            truthful_binary_choices(1000, 9000, 7000),
            truthful_binary_choices(1000, 9000, 3000),
            truthful_binary_choices(200, 2500, 500),
            truthful_binary_choices(200, 2500, 1800),
        )
        # Founder lies maximally ('A','A','A' on shares & timing, 'B','B','B' on earnout)
        bluffed = binding_choice_double_auction(
            opp,
            ["A", "A", "A"],
            truthful_binary_choices(50, 400, 350),
            ["B", "B", "B"],
            truthful_binary_choices(1000, 9000, 3000),
            ["A", "A", "A"],
            truthful_binary_choices(200, 2500, 1800),
        )
        self.assertFalse(bluffed.buyout_executed)
        self.assertFalse(bluffed.earnout_executed)
        self.assertFalse(bluffed.installments_executed)
        self.assertEqual(bluffed.true_founder_gain_cents, 0)
        self.assertLess(bluffed.true_founder_gain_cents, truthful.true_founder_gain_cents)

    def test_monte_carlo_1000_truthful_surplus_above_85pct(self) -> None:
        rng = random.Random(20261208)
        tot_max = 0
        tot_got = 0
        for i in range(1000):
            lo, hi = 50, 450
            vf = rng.randint(lo, 280)
            vi = rng.randint(200, hi)
            pf = rng.randint(3500, 8500)
            pi = rng.randint(1500, 6500)
            rf = rng.randint(300, 1600)
            ri = rng.randint(800, 2400)
            opp = DisputeOpportunity(
                case_id=f"MC{i}",
                domain_label="mc",
                buyout_shares=rng.randint(20_000, 100_000),
                share_anchor_low_cents=lo,
                share_anchor_high_cents=hi,
                true_founder_share_val_cents=vf,
                true_investor_share_val_cents=vi,
                earnout_face_cents=rng.randint(100_000_00, 400_000_00),
                true_founder_prob_bps=pf,
                true_investor_prob_bps=pi,
                timing_principal_cents=rng.randint(100_000_00, 400_000_00),
                true_founder_rate_bps=rf,
                true_investor_rate_bps=ri,
            )
            tot_max += max_theoretical_surplus_cents(opp)
            out = binding_choice_double_auction(
                opp,
                truthful_binary_choices(lo, hi, vf),
                truthful_binary_choices(lo, hi, vi),
                truthful_binary_choices(1000, 9000, pf),
                truthful_binary_choices(1000, 9000, pi),
                truthful_binary_choices(200, 2500, rf),
                truthful_binary_choices(200, 2500, ri),
            )
            tot_got += out.true_joint_surplus_cents
        self.assertGreaterEqual(tot_got / tot_max, 0.85)


if __name__ == "__main__":
    unittest.main()
