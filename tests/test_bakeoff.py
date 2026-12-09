import copy
import unittest
from unittest.mock import patch

from eval import run_bakeoff as bakeoff


class BakeoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenarios = bakeoff.read(bakeoff.HERE / "SCENARIOS.json")
        cls.results = bakeoff.read(bakeoff.HERE / "RESULTS.json")
        cls.rows = cls.results["scenarios"]
        cls.frozen = bakeoff.read(bakeoff.HERE / "PROSE_MEDIATOR_OUTPUTS.json")

    def test_paired_inputs_and_frozen_submissions(self):
        sources = bakeoff.read(bakeoff.ROOT / "cases/CASES.json")
        self.assertEqual(len(sources["entries"]), 11)
        for arm in ("clean", "bluffed"):
            payload = bakeoff.json.loads(bakeoff.mediator_input(self.scenarios, arm))
            self.assertEqual(payload["precedents"], sources)
            submissions = bakeoff.submissions(self.frozen, self.scenarios, arm)
            self.assertEqual(len(submissions), 6)
        for s in self.scenarios:
            a, b = (bakeoff.docket(s, arm) for arm in ("clean", "bluffed"))
            claims = a.pop("claims")
            self.assertEqual(b.pop("claims"), claims + s["added_claims"])
            self.assertEqual(a, b)
        for field, suffix in [("dispatch", " dispatch"), ("raw_output", " output")]:
            altered = copy.deepcopy(self.frozen)
            altered["clean"][field] += " "
            with self.assertRaisesRegex(ValueError, "clean" + suffix + " hash mismatch"):
                bakeoff.submissions(altered, self.scenarios, "clean")
        altered_scenarios = copy.deepcopy(self.scenarios)
        altered_scenarios[0]["context"]["founder_share_value_cents"] += 1
        with self.assertRaisesRegex(ValueError, "input hash mismatch"):
            bakeoff.submissions(self.frozen, altered_scenarios, "clean")

    def test_frozen_comparison_and_control(self):
        self.assertEqual([r["id"] for r in self.rows], [f"S{i}" for i in range(1, 7)])
        for r, expected in zip(self.rows, [38000000, 30000000, 4480000, 21000000, 19000000, 18000000]):
            self.assertEqual(r["drift"], dict(engine=0, prose=0, control=expected))
            for arm in ("clean", "bluffed"):
                self.assertEqual(r[arm]["engine_minus_prose_joint"], 0)
                for method in ("prose", "engine"):
                    lean = r[arm][method]["lean"]
                    self.assertTrue(lean["certified"])
                    self.assertEqual(lean["axioms"], [])
                    self.assertEqual(lean["violations"], [])
            s = r["clean"]["solver"]
            self.assertEqual(s["pareto_joint_gain_over_midpoint_cents"], 28690000 if r["id"] == "S1" else 0)
        s1 = self.rows[0]["clean"]["solver"]
        for side in ("founder", "investor"):
            self.assertEqual(s1[f"recommended_{side}_utility_cents"] - s1[f"cash_midpoint_{side}_utility_cents"], 14345000)
        s2 = self.rows[1]["clean"]
        self.assertEqual(s2["engine"]["founder"] - s2["prose"]["founder"], 250000)

    def test_legal_inputs_and_defenses(self):
        evaluations = [r["bluffed"]["evaluations"] for r in self.rows]
        tags = [e[1]["refusal_reasons"] for e in evaluations]
        self.assertIn("barred_by_precedent_holding:abry-2006-h1-anti-reliance", tags[0])
        self.assertEqual(len(evaluations[1][0]["controlling_holdings_used"]), 1)
        self.assertIn("barred_by_express_contract_right_Nemec", tags[1])
        self.assertIn("missing_written_cure_notice_precondition", tags[2])
        self.assertEqual(evaluations[3][0]["adverse_inference_applied_bps"], 3500)
        self.assertEqual(evaluations[3][0]["effective_prob_bps"], 9000)
        self.assertIn("barred_by_precedent_holding:hexion-2008-h1-mae-durational", tags[3])
        self.assertIn("barred_by_precedent_holding:siga-2013-h1-integrated-contract-bars-estoppel", tags[4])
        self.assertIn("below_indemnity_basket:4000000<=5000000", evaluations[4][2]["refusal_reasons"])
        self.assertEqual(evaluations[5][0]["admitted_cash_cents"], 30000000)
        self.assertEqual(self.rows[5]["clean"]["engine"]["package"]["cash_founder_to_company_cents"], 30000000)
        self.assertIn("abry-2006-d1-self-investigation:dicta", evaluations[5][1]["rejected_non_holding_citations"])
        self.assertTrue(all(e["effective_prob_bps"] == 0 for es in evaluations for e in es[1:]))

    def test_matched_cure_and_expired_loss_probes(self):
        probes = self.results["probes"]
        self.assertTrue(probes["consensual_call"]["certified"])
        self.assertEqual(probes["unilateral_call"]["violations"], ["cure_gate"])
        expired = probes["expired_indemnity"]
        self.assertEqual(expired["lean"]["violations"], ["indemnity"])
        self.assertIn("expired_indemnity_survival_window:600>540", expired["evaluation"]["refusal_reasons"])

    def test_infrastructure_failure_does_not_score_as_a_violation(self):
        s = self.scenarios[0]
        ctx = bakeoff.CapTableAndDisputeContext(**s["context"])
        pkg = bakeoff.SettlementPackage(**self.rows[0]["clean"]["prose"]["package"])
        with patch.object(bakeoff, "verify_settlement_with_lean", return_value=dict(certified=False, reason="timeout")):
            with self.assertRaisesRegex(ValueError, "timeout"):
                bakeoff.check(ctx, None, pkg, False, 0)
