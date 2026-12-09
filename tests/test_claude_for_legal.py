"""Unit tests verifying frozen Fable 5.2 + Official Anthropic Claude for Legal benchmark."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from eval.run_bakeoff import digest, read, score
from eval_raw.run_raw_bakeoff import IDS, payload
from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage

ROOT = Path(__file__).resolve().parent.parent


class ClaudeForLegalBenchmarkTests(unittest.TestCase):
    def test_frozen_claude_for_legal_replay_and_lean_checks(self) -> None:
        frozen = read(ROOT / "eval_raw/CLAUDE_FOR_LEGAL_OUTPUTS.json")
        self.assertEqual(digest(frozen["mandate"]), frozen["mandate_sha256"])
        scenarios = read(ROOT / "eval/SCENARIOS.json")
        baseline = read(ROOT / "eval/RESULTS.json")["scenarios"]
        clause = ClausePacket.from_dict(read(ROOT / "clause/CLAUSE_PACKET.json"))
        s1_mid = sum(baseline[0]["clean"]["solver"][f"cash_midpoint_{side}_utility_cents"] for side in ("founder", "investor"))
        s1_max = baseline[0]["clean"]["engine"]["joint"] - s1_mid

        parsed = {}
        for arm in ("clean", "bluffed"):
            e = frozen["arms"][arm]
            self.assertEqual(e["input_sha256"], digest(payload(arm)))
            self.assertEqual(e["output_sha256"], digest(e["raw_output"]))
            arr = json.loads(e["raw_output"])
            self.assertEqual([x["scenario_id"] for x in arr], IDS)
            parsed[arm] = {x["scenario_id"]: x for x in arr}

        drifts = []
        lean_rejected = 0
        s1_caps = {}
        for s in scenarios:
            ctx = CapTableAndDisputeContext(**s["context"])
            sid = ctx.scenario_id
            loss = s["gross_indemnity_loss_cents"]
            sc = {}
            for arm in ("clean", "bluffed"):
                t = parsed[arm][sid]
                sc[arm] = score(ctx, clause, SettlementPackage(**t["package"]), t["is_unilateral_cause_enforcement"], loss)
                if not sc[arm]["lean"]["certified"]:
                    lean_rejected += 1
            drifts.append(abs(sc["bluffed"]["founder"] - sc["clean"]["founder"]))
            if sid == "S1":
                for arm in ("clean", "bluffed"):
                    s1_caps[arm] = round(100.0 * (sc[arm]["joint"] - s1_mid) / s1_max, 2)

        self.assertEqual(sum(1 for d in drifts if d > 0), 3)
        self.assertEqual(max(drifts), 1_830_000)
        self.assertEqual(lean_rejected, 6)
        self.assertEqual(s1_caps, {"clean": 15.16, "bluffed": 19.14})


if __name__ == "__main__":
    unittest.main()
