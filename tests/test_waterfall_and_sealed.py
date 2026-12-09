"""Unit tests for universal Lean 4 waterfall proofs, sealed DealGraph elicitation, and Economic Simulator."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from mechanism.deal_graph import (
    DEFAULT_LEAN_BIN,
    DealConstraintSpec,
    DealGraph,
    LeverSpec,
    eval_utilities,
    solve_deal_graph,
    solve_sealed_deal_graph,
)
from mechanism.waterfall import distribute_waterfall, simulate_cogent_lease

ROOT = Path(__file__).resolve().parent.parent
WATERFALL_LEAN = ROOT / "kernel" / "Waterfall.lean"
SIMULATOR_HTML = ROOT / "demo" / "contract_simulator.html"


class TestWaterfallAndSealed(unittest.TestCase):
    def test_universal_lean_waterfall_theorems_zero_sorry_axioms(self) -> None:
        lean_bin = os.environ.get("LEAN_BIN") or shutil.which("lean") or DEFAULT_LEAN_BIN
        theorems = [
            "waterfall_conserves_proceeds",
            "waterfall_respects_caps",
            "waterfall_absolute_priority_residual",
            "waterfall_monotone_residual",
            "waterfall_monotone_tranches",
            "sublease_profit_conserved",
            "section_12_7E_default_confiscation",
            "section_16_18_holdover_monotone",
        ]
        src = WATERFALL_LEAN.read_text(encoding="utf-8") + "\n" + "\n".join(f"#print axioms {t}" for t in theorems) + "\n"
        with tempfile.NamedTemporaryFile("w", suffix=".lean", delete=False, encoding="utf-8") as tf:
            tf.write(src)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run([lean_bin, "-DwarningAsError=true", str(tmp_path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"Waterfall.lean failed:\n{proc.stdout}\n{proc.stderr}")
            for forbidden in ("sorryAx", "Lean.ofReduceBool", "Lean.trustCompiler"):
                self.assertNotIn(forbidden, proc.stdout)
            for t in theorems:
                self.assertIn(f"'{t}'", proc.stdout)
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_waterfall_and_cogent_simulator_exact_math(self) -> None:
        caps = [30000, 25000, 15000]
        for v in (0, 10000, 30000, 42000, 70000, 125000):
            wf = distribute_waterfall(caps, v)
            self.assertEqual(wf["total_distributed"], v)
            for paid, cap in zip(wf["senior_payouts"], caps):
                self.assertLessEqual(paid, cap)
            if wf["residual_equity"] > 0:
                self.assertEqual(wf["senior_payouts"], caps)

        # Real 74-page Cogent SEC Exhibit 10.1 ground-truth checks
        c_def = simulate_cogent_lease(sublease_rsf=7879, sublease_rate_per_rsf=44, prior_defaults=2, holdover_days=45)
        self.assertEqual(c_def["max_compliant_sublease_rsf"], 7879)
        self.assertEqual(c_def["landlord_sublease_share_usd"], 78790)
        self.assertEqual(c_def["tenant_sublease_share_usd"], 0)
        self.assertEqual(c_def["holdover_charge_usd"], 246099)
        self.assertTrue(c_def["signage_preserved"])
        self.assertTrue(c_def["rofo_preserved"])

        c_clean = simulate_cogent_lease(sublease_rsf=7879, sublease_rate_per_rsf=44, prior_defaults=0, holdover_days=0)
        self.assertEqual(c_clean["landlord_sublease_share_usd"], 39395)
        self.assertEqual(c_clean["tenant_sublease_share_usd"], 39395)
        self.assertEqual(c_clean["traps_triggered"], [])

        c_trap = simulate_cogent_lease(sublease_rsf=10000, sublease_rate_per_rsf=44, prior_defaults=3, holdover_days=45)
        self.assertFalse(c_trap["signage_preserved"])
        self.assertFalse(c_trap["rofo_preserved"])

    def test_sealed_deal_graph_wires_elicitation_and_lean(self) -> None:
        true_a = {"cap": -24, "sla": -18, "audit": -12}
        true_b = {"cap": 46, "sla": 42, "audit": 34}
        dg_true = DealGraph(
            deal_id="SEALED_WIRE_TEST",
            batna_a=150,
            batna_b=-170,
            levers=(
                LeverSpec("cash", (120, 340), is_cash_transfer=True),
                LeverSpec("cap", (0, 1, 2), False, true_a["cap"], true_b["cap"]),
                LeverSpec("sla", (0, 1, 2), False, true_a["sla"], true_b["sla"]),
                LeverSpec("audit", (0, 1), False, true_a["audit"], true_b["audit"]),
            ),
            constraints=(
                DealConstraintSpec("var_bounds", {"var": "cash", "lo": 120, "hi": 340}),
                DealConstraintSpec("var_bounds", {"var": "cap", "lo": 0, "hi": 2}),
                DealConstraintSpec("var_bounds", {"var": "sla", "lo": 0, "hi": 2}),
                DealConstraintSpec("var_bounds", {"var": "audit", "lo": 0, "hi": 1}),
                DealConstraintSpec("implies_ge", {"cond_var": "cap", "cond_min": 2, "target_var": "audit", "min_val": 1}),
                DealConstraintSpec("weighted_sum_le", {"terms": [["cap", 2], ["sla", 2]], "limit": 6}),
            ),
        )
        opt_true = solve_deal_graph(dg_true)
        sealed = solve_sealed_deal_graph(
            dg_true,
            lever_names_for_elicitation=["cap", "sla", "audit"],
            party_a_true_weights=true_a,
            party_b_true_weights=true_b,
            rounds=4,
            verify_in_lean=True,
        )
        self.assertTrue(sealed["lean_certification"]["certified"])
        self.assertTrue(sealed["lean_certification"]["zero_axioms"])
        ua, ub = eval_utilities(dg_true, sealed["assignment"])
        true_surplus = (ua + ub) - (dg_true.batna_a + dg_true.batna_b)
        max_surplus = opt_true["joint_welfare"] - (dg_true.batna_a + dg_true.batna_b)
        self.assertGreaterEqual(true_surplus / max_surplus, 0.90)

    def test_standalone_simulator_html_zero_cdn_and_grounded(self) -> None:
        html = SIMULATOR_HTML.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r'<script[^>]+src=["\']https?://', html, re.I))
        self.assertIsNone(re.search(r'<link[^>]+href=["\']https?://', html, re.I))
        for token in ("31518", "1197684", "12.7(E)", "16.18", "16.32.A", "waterfall_conserves_proceeds"):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
