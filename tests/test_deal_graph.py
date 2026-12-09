"""Unit tests for the domain-agnostic DealGraph kernel, optimizer, and 18 unseen contracts."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from mechanism.deal_graph import (
    DEALGRAPH_LEAN,
    DEFAULT_LEAN_BIN,
    DealConstraintSpec,
    DealGraph,
    LeverSpec,
    check_constraints_python,
    solve_deal_graph,
    verify_batch_in_lean,
)

ROOT = Path(__file__).resolve().parent.parent
UNSEEN_PATH = ROOT / "eval_raw" / "UNSEEN_CONTRACTS_18.json"


class TestDealGraph(unittest.TestCase):
    def test_kernel_compiles_clean_and_is_domain_agnostic(self) -> None:
        src = DEALGRAPH_LEAN.read_text(encoding="utf-8").lower()
        for forbidden in ("cap_table", "vesting", "saas", "lease", "warranty", "patent", "shares"):
            self.assertNotIn(forbidden, src, f"DealGraph.lean must remain domain-agnostic (found {forbidden!r})")

        lean_bin = os.environ.get("LEAN_BIN") or shutil.which("lean") or DEFAULT_LEAN_BIN
        proc = subprocess.run([lean_bin, "-DwarningAsError=true", str(DEALGRAPH_LEAN)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"DealGraph.lean failed: {proc.stdout}\n{proc.stderr}")

    def test_solver_and_lean_catch_every_constraint_kind(self) -> None:
        dg = DealGraph(
            deal_id="SYNTH_TEST",
            batna_a=100,
            batna_b=-120,
            levers=(
                LeverSpec("cash", (100, 300), is_cash_transfer=True),
                LeverSpec("x", (0, 1, 2), False, -10, 30),
                LeverSpec("y", (0, 1), False, -15, 35),
            ),
            constraints=(
                DealConstraintSpec("var_bounds", {"var": "cash", "lo": 100, "hi": 300}),
                DealConstraintSpec("var_bounds", {"var": "x", "lo": 0, "hi": 2}),
                DealConstraintSpec("var_bounds", {"var": "y", "lo": 0, "hi": 1}),
                DealConstraintSpec("implies_ge", {"cond_var": "x", "cond_min": 2, "target_var": "y", "min_val": 1}),
                DealConstraintSpec("implies_le", {"cond_var": "y", "cond_min": 1, "target_var": "cash", "max_val": 250}),
                DealConstraintSpec("weighted_sum_le", {"terms": [["x", 2], ["y", 1]], "limit": 4}),
            ),
        )
        opt = solve_deal_graph(dg)
        bad_bounds = dict(opt["assignment"], cash=350)
        bad_implies_ge = {"cash": 150, "x": 2, "y": 0}
        bad_implies_le = {"cash": 260, "x": 1, "y": 1}
        bad_weighted = {"cash": 150, "x": 2, "y": 1}  # 2*2 + 1 = 5 > 4

        res = verify_batch_in_lean(
            [
                ("OPT", dg, opt["assignment"]),
                ("BAD_BOUNDS", dg, bad_bounds),
                ("BAD_IMP_GE", dg, bad_implies_ge),
                ("BAD_IMP_LE", dg, bad_implies_le),
                ("BAD_SUM", dg, bad_weighted),
            ]
        )
        self.assertTrue(res["OPT"]["certified"])
        self.assertTrue(res["OPT"]["zero_axioms"])
        for tag in ("BAD_BOUNDS", "BAD_IMP_GE", "BAD_IMP_LE", "BAD_SUM"):
            self.assertFalse(res[tag]["certified"], f"Lean should reject {tag}")
            self.assertTrue(res[tag]["violations"], f"Python should report violations on {tag}")

    def test_unseen_18_contracts_certify_in_lean(self) -> None:
        data = json.loads(UNSEEN_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 18)
        domains = {}
        batch = []
        for rec in data["contracts"]:
            domains[rec["domain"]] = domains.get(rec["domain"], 0) + 1
            dg = DealGraph.from_dict(rec["ground_truth"])
            opt = solve_deal_graph(dg)
            self.assertEqual(opt["assignment"], rec["optimal"]["assignment"])
            self.assertGreater(rec["max_surplus"], 0)
            self.assertEqual(check_constraints_python(dg, opt["assignment"]), [])
            batch.append((dg.deal_id, dg, opt["assignment"]))

        self.assertEqual(domains, {"saas_msa": 6, "commercial_lease": 6, "supply_chain_epc": 6})
        lean_res = verify_batch_in_lean(batch)
        self.assertTrue(all(r["certified"] and r["zero_axioms"] for r in lean_res.values()))

    def test_unseen_benchmark_replay_matches_frozen_results(self) -> None:
        proc = subprocess.run(
            ["python3", str(ROOT / "eval_raw" / "run_unseen_benchmark.py"), "--verify"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"Unseen benchmark verify failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("216/216 Lean checks & 12/12 SHA-256 receipts match", proc.stdout)

    def test_sec_edgar_9_benchmark_replay_matches_frozen_results(self) -> None:
        proc = subprocess.run(
            ["python3", str(ROOT / "eval_raw" / "run_sec_edgar_benchmark.py"), "--verify"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"SEC EDGAR 9 verify failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("54/54 Lean checks & 6/6 SHA-256 receipts match", proc.stdout)

    def test_sec_fulltext_25_statistical_verification(self) -> None:
        proc = subprocess.run(
            ["python3", str(ROOT / "eval_raw" / "run_sec_fulltext_25.py"), "--verify"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"SEC fulltext 25 verify failed:\n{proc.stdout}\n{proc.stderr}")
        self.assertIn("375/375 lab-clause checks, 25/25 Lean proofs & 3/3 SHA-256 receipts match", proc.stdout)


if __name__ == "__main__":
    unittest.main()
