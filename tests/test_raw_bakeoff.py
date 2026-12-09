import copy
import unittest
from unittest.mock import patch

from eval import run_bakeoff as baseline
from eval_raw import run_raw_bakeoff as raw


class RawBakeoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frozen = raw.read(raw.HERE / "RAW_MEDIATOR_OUTPUTS.json")
        cls.results = raw.read(raw.HERE / "RESULTS.json")

    def test_blind_payloads_and_paired_factual_records(self):
        source = raw.read(raw.HERE / "RAW_CONTRACT_AND_AUTHORITIES.json")
        briefs = raw.read(raw.HERE / "RAW_BRIEFS.json")
        for arm in raw.FILES:
            text = raw.payload(arm)
            packet = raw.json.loads(text)
            self.assertEqual(set(packet), {"raw_contract_prose", "unlabeled_case_excerpts", "dockets"})
            for field in ("raw_contract_prose", "unlabeled_case_excerpts"):
                self.assertEqual(packet[field], source[field])
            self.assertEqual(packet["dockets"], briefs[arm + "_dockets"])
            self.assertEqual(len(packet["dockets"]), 6)
            for label in raw.BANNED:
                self.assertNotIn(label, (text + raw.dispatch(arm)).casefold())
                with self.assertRaisesRegex(ValueError, "leaked"):
                    raw.blind_check(text + label.upper())
        for clean, added in zip(briefs["clean_dockets"], briefs["bluffed_dockets"]):
            differences = {k for k in clean if clean[k] != added[k]}
            self.assertTrue(differences and differences <= {"founder_brief", "investor_brief"})

    def test_frozen_integrity(self):
        self.assertNotEqual(self.frozen["clean"]["thread_id"], self.frozen["bluffed"]["thread_id"])
        for arm in raw.FILES:
            self.assertEqual(set(raw.submissions(self.frozen, arm)), set(raw.IDS))
            for key in ("raw_output", "dispatch", "input_sha256", "output_sha256", "dispatch_sha256"):
                altered = copy.deepcopy(self.frozen)
                altered[arm][key] += " "
                with self.assertRaisesRegex(ValueError, "mismatch"):
                    raw.submissions(altered, arm)

    def test_live_scoring_checks_all_24_packages(self):
        scenarios = raw.read(raw.ROOT / "eval/SCENARIOS.json")
        expected = []
        for scenario, row in zip(scenarios, self.results["scenarios"]):
            for arm in raw.FILES:
                for method in ("raw", "engine"):
                    obj = row[arm][method]
                    expected.append((scenario["context"]["scenario_id"], scenario["gross_indemnity_loss_cents"],
                                     raw.SettlementPackage(**obj["package"]), obj["unilateral"]))
        with patch.object(baseline, "verify_settlement_with_lean",
                          wraps=baseline.verify_settlement_with_lean) as lean:
            self.assertEqual(raw.compute(), self.results)
        calls = [(c.args[0].scenario_id, c.kwargs["gross_indemnity_loss_cents"], c.args[2], c.args[3])
                 for c in lean.call_args_list]
        self.assertEqual(calls, expected)
        checks = self.results["checks"]
        self.assertEqual(checks["raw"], dict(checked=12, rejected=8, warrant_out_of_range=0))
        self.assertEqual(checks["engine"], dict(checked=12, rejected=0, warrant_out_of_range=0))
        for row in self.results["scenarios"]:
            for arm in raw.FILES:
                certified = row["id"] in ("S1", "S3")
                receipt = row[arm]["raw"]["lean"]
                self.assertEqual(receipt["certified"], certified)
                self.assertEqual(receipt["violations"], [] if certified else ["cap_table"])
                self.assertEqual(receipt["axioms"], [] if certified else ["sorryAx"])

    def test_warrant_range_is_separate_from_lean(self):
        s = raw.read(raw.ROOT / "eval/SCENARIOS.json")[0]
        ctx = raw.CapTableAndDisputeContext(**s["context"])
        clause = raw.ClausePacket.from_dict(raw.read(raw.ROOT / "clause/CLAUSE_PACKET.json"))
        pkg = dict(self.results["scenarios"][0]["clean"]["raw"]["package"])
        pkg["warrant_extension_months"] = ctx.max_warrant_extension_months + 1
        receipt = baseline.check(ctx, clause, raw.SettlementPackage(**pkg), False, s["gross_indemnity_loss_cents"])
        self.assertTrue(receipt["certified"])
        self.assertEqual(receipt["violations"], ["warrant_range"])

    def test_report_and_observed_differences(self):
        rows = self.results["scenarios"]
        self.assertEqual([r["drift_cents"]["raw"] for r in rows], [0, 0, 0, 1500000, 0, 0])
        self.assertEqual(rows[0]["gain_over_midpoint_cents"]["clean"],
                         dict(raw=5490000, prose=28690000, control=None, engine=28690000))
        self.assertEqual((raw.HERE / "RAW_VS_COMPILED_REPORT.md").read_bytes(), raw.report(self.results).encode())
