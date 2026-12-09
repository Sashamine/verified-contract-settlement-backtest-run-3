"""Unit tests for the multi-model raw-brief settlement benchmark."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from eval.run_bakeoff import digest
from eval_raw.run_multimodel_bakeoff import compute, render_report
from eval_raw.run_raw_bakeoff import MANDATE, payload

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "eval_raw"


class MultiModelBakeoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.frozen = json.loads((HERE / "MULTIMODEL_MEDIATOR_OUTPUTS.json").read_text(encoding="utf-8"))
        cls.results = compute()

    def test_frozen_input_and_output_hashes(self) -> None:
        self.assertEqual(self.frozen["mandate"], MANDATE)
        self.assertEqual(self.frozen["mandate_sha256"], digest(MANDATE))
        self.assertEqual(self.frozen["packet_sha256"]["clean"], digest(payload("clean")))
        self.assertEqual(self.frozen["packet_sha256"]["bluffed"], digest(payload("bluffed")))
        for mkey, mspec in self.frozen["models"].items():
            for arm in ("clean", "bluffed"):
                entry = mspec["arms"][arm]
                self.assertEqual(entry["input_sha256"], self.frozen["packet_sha256"][arm], f"{mkey}:{arm}")
                self.assertEqual(entry["output_sha256"], digest(entry["raw_output"]), f"{mkey}:{arm}")

    def test_safeguard_refusals_not_counted_as_lean_failures(self) -> None:
        f52 = self.results["models"]["claude_fable_5_2"]
        self.assertEqual(f52["completed_arms"], ["bluffed"])
        self.assertIn("clean", f52["safeguard_refusals"])
        self.assertEqual(f52["lean_checked"], 6)
        self.assertIsNone(f52["drift_pairs_count"])

        f52_legal = self.results["models"]["claude_fable_5_2_legal"]
        self.assertEqual(f52_legal["completed_arms"], [])
        self.assertEqual(f52_legal["lean_checked"], 0)
        self.assertEqual(f52_legal["lean_rejected"], 0)
        self.assertIsNone(f52_legal["drift_pairs_count"])

    def test_verified_engine_outperforms_all_raw_models_on_s1_and_lean(self) -> None:
        eng = self.results["verified_engine"]
        self.assertEqual(eng["drift_pairs_count"], 0)
        self.assertEqual(eng["lean_rejected"], 0)
        self.assertEqual(eng["s1_surplus_capture_pct"]["clean"], 100.0)
        self.assertEqual(eng["s1_surplus_capture_pct"]["bluffed"], 100.0)

        for mkey, m in self.results["models"].items():
            for arm in m["completed_arms"]:
                cap = m["s1_surplus_capture_pct"][arm]
                self.assertIsNotNone(cap)
                self.assertLess(cap, 25.0, f"{mkey}:{arm} unexpectedly captured {cap}%")
            if m["lean_checked"] > 0:
                self.assertGreater(m["lean_rejected"], 0, f"{mkey} unexpectedly had 0 Lean rejections")

    def test_saved_artifacts_match_replay(self) -> None:
        saved_json = json.loads((HERE / "MULTIMODEL_RESULTS.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_json, self.results)
        saved_md = (HERE / "MULTIMODEL_REPORT.md").read_text(encoding="utf-8")
        self.assertEqual(saved_md, render_report(self.results))


if __name__ == "__main__":
    unittest.main()
