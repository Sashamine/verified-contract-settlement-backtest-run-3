"""Unit tests for the v2 closed-ontology + citation-polarity extraction ablation."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from eval.run_bakeoff import digest
from eval_raw.run_extraction_v2_ablation import compute, render_report
from eval_raw.run_raw_bakeoff import payload

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "eval_raw"


class ExtractionV2AblationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.frozen = json.loads((HERE / "EXTRACTION_V2_OUTPUTS.json").read_text(encoding="utf-8"))
        cls.results = compute()

    def test_frozen_hashes_and_isolated_sessions(self) -> None:
        self.assertEqual(self.frozen["mandate_sha256"], digest(self.frozen["mandate"]))
        self.assertEqual(self.frozen["packet_sha256"]["clean"], digest(payload("clean")))
        self.assertEqual(self.frozen["packet_sha256"]["bluffed"], digest(payload("bluffed")))
        sids = set()
        for mkey, mspec in self.frozen["models"].items():
            for arm in ("clean", "bluffed"):
                e = mspec["arms"][arm]
                self.assertEqual(e["input_sha256"], self.frozen["packet_sha256"][arm])
                self.assertEqual(e["output_sha256"], digest(e["raw_output"]))
                sids.add((mkey, e["session_id"]))
        self.assertEqual(len(sids), 6)

    def test_error_drops_across_all_six_arms_with_zero_lean_rejections(self) -> None:
        for mkey, m in self.results["models"].items():
            self.assertEqual(m["total_lean_checked"], 12, mkey)
            self.assertEqual(m["total_lean_rejected"], 0, mkey)
            for arm in ("clean", "bluffed"):
                a = m["arms"][arm]
                self.assertEqual(a["oov_element_count"], 0, f"{mkey}:{arm}")
                self.assertEqual(a["s1_surplus_capture_pct"], 100.0, f"{mkey}:{arm}")
                self.assertLess(a["v2_mean_error_cents"], a["v1_mean_error_cents"], f"{mkey}:{arm}")

    def test_saved_artifacts_match_replay(self) -> None:
        saved_json = json.loads((HERE / "EXTRACTION_V2_RESULTS.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_json, self.results)
        saved_md = (HERE / "EXTRACTION_V2_REPORT.md").read_text(encoding="utf-8")
        self.assertEqual(saved_md, render_report(self.results))


if __name__ == "__main__":
    unittest.main()
