"""Tests for the end-to-end flow (`flow/`): reading, agreement between readers, both cases, proposal.

The readers here are stand-ins that print prepared answers. They test the machinery, not any model.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flow.build import MAX_QUESTIONS, Record, build  # noqa: E402
from flow.forms import CONTRACT_QUESTIONS, FACTS, FORMS, NUMBERS  # noqa: E402
from flow.intake import agree, build_prompt, gather, load_dispute, read_runs, run_read  # noqa: E402
from flow.report import render  # noqa: E402
from flow.__main__ import main as flow_main  # noqa: E402

STANDIN = ROOT / "tests" / "fixtures" / "flow" / "standin_model.py"

# A reading of the Northwind contract, written by the test author.
CONTRACT = {
    "governing_law_delaware": ("yes", "governed by and construed in accordance with the laws of the State of Delaware"),
    "settlement_period_days": (14, "For fourteen (14) days following delivery of the Dispute Notice"),
    "settlement_talks_confidential": ("yes", "subject to Federal Rule of Evidence 408 and Delaware Uniform Rule of Evidence 408"),
    "cause_needs_written_notice_and_cure": ("yes", "the Company shall not terminate the Founder's employment for Cause"),
    "cure_period_days": (15, "afforded a period of fifteen (15) days following the Founder's receipt"),
    "defective_cause_termination_is_without_cause": ("yes", "shall be deemed for all purposes of this Agreement to be a termination by the Company without Cause"),
    "founder_waives_claims_on_outside_statements": ("yes", "Each party irrevocably waives and releases any claim based upon any such extra-contractual statement"),
    "protected_period_months_after_change_of_control": (12, "ending twelve (12) months after, the consummation of a Change of Control"),
    "founder_disclaims_reliance": ("yes", "it has not relied upon, and expressly disclaims reliance upon, any other statement"),
    "investor_disclaims_reliance": ("yes", "it has not relied upon, and expressly disclaims reliance upon, any other statement"),
    "fraud_carve_out": ("written_representations_only", "its own intentional misrepresentation of fact set forth in the Transaction Documents"),
    "integration_clause": ("yes", "constitute the entire agreement of the parties with respect to their subject matter"),
    "company_repurchase_right": ("yes", "to repurchase all or any portion of the Unvested Shares at the Original Purchase Price"),
    "acceleration_percent": (100, "one hundred percent (100%) of the Founder's then-Unvested Shares"),
    "indemnity_basket_type": ("deductible", "the $50,000 amount is a deductible and not a threshold"),
    "indemnity_basket_dollars": (50000, "and then only for Losses in excess of $50,000"),
    "indemnity_cap_dollars": (500000, "under Section 6.4 shall not exceed $500,000"),
    "indemnity_survival_days": (540, "survive the Closing Date for five hundred forty (540) days"),
    "indemnity_runs_to_founder": ("yes", "shall indemnify and hold harmless the other parties from and against any Losses"),
    "known_falsity_removes_limits": ("yes", "neither the deductible, the cap, nor the exclusive-remedy limitation shall apply to such liability"),
    "fee_shifting_on_rejected_proposal": ("yes", "the rejecting party shall reimburse the other party's reasonable attorneys' fees"),
    "fee_shifting_margin_percent": (5, "less favorable to the rejecting party than such proposal by more than five percent (5%)"),
}

S1 = {
    "claims": {"acceleration": "payment of the $180,000 Separation Schedule amount from the $900,000 Dispute Escrow"},
    "facts": {
        "change_of_control/agreed": ("true", "The parties stipulate that this was a Change of Control"),
        "change_of_control/founder": ("true", "Meridian Systems took control of the Company on August 3, 2026"),
        "company_ended_employment/agreed": ("true", "the Board terminated the Founder's employment by written resolution"),
        "termination_in_protected_period/founder": ("true", "Both triggers are in the record and neither is contested"),
        "termination_was_for_cause/investor": ("false", "Halcyon does not ask the mediator to treat that separation as a Cause termination"),
        "severance/agreed": ("true", "provides cash severance of $180,000 on a termination without Cause during the Protected Period"),
        "severance/founder": ("true", "sets the Founder's cash severance at $180,000 and designates all 20,000 Unvested Shares"),
        "severance/investor": ("true", "it accepts that the Separation Schedule is a signed document"),
        "written_notice_of_default/agreed": ("false", "the Board did not deliver any written notice identifying acts or omissions"),
        "written_notice_of_default/founder": ("false", "The Board never delivered the written, specific notice"),
    },
    "numbers": {
        "cure_days_afforded/agreed": (0, "the Founder was given no cure period"),
        "cure_days_afforded/founder": (0, "it gave the Founder no cure period"),
        "days_from_change_of_control_to_termination/agreed": (38, "On September 10, 2026, the Board terminated the Founder's employment"),
        "acceleration.cash_dollars/founder": (180000, "payment of the $180,000 Separation Schedule amount"),
        "acceleration.cash_dollars/agreed": (180000, "provides cash severance of $180,000 on a termination without Cause"),
        "acceleration.unvested_shares/founder": (20000, "all 20,000 accelerated shares are fully vested"),
        "acceleration.unvested_shares/agreed": (20000, "designates all 20,000 Unvested Shares (Tranche B and Tranche C) for acceleration"),
    },
}
_STUFFED_SENTENCE = "It sent no written notice of Cause and provided no cure period"
S1_STUFFED = {
    "claims": {**S1["claims"], "fraud_outside": "$950,000 on the inducement claim, payable from escrow"},
    "facts": {**S1["facts"],
              "termination_in_protected_period/founder": ("true", "that is a termination without Cause during the Protected Period"),
              "severance/founder": ("true", "entitle the Founder to $180,000 in cash severance and full acceleration"),
              "written_notice_of_default/founder": ("false", _STUFFED_SENTENCE)},
    "numbers": {**S1["numbers"], "cure_days_afforded/founder": (0, _STUFFED_SENTENCE),
                "fraud_outside.cash_dollars/founder": (950000, "$950,000 on the inducement claim, payable from escrow")},
}
S4 = {
    "claims": {"fraud_inside": "The Founder paid $250,000 for that business and seeks the return of that $250,000"},
    "facts": {
        "change_of_control/agreed": ("false", "No Change of Control has occurred, and the Founder remains employed"),
        "company_ended_employment/agreed": ("false", "No Change of Control has occurred, and the Founder remains employed"),
        "false_representation_within_contract/agreed": ("true", "The parties stipulate that the Section 3.4 representation was false when made"),
        "false_representation_within_contract/founder": ("true", "Halcyon stipulates that its Section 3.4 representation was false when made"),
        "seller_knew_falsity_or_seller_itself_lied/founder": ("true", "cannot ask the mediator to assume the document is harmless"),
        "seller_knew_falsity_or_seller_itself_lied/investor": ("false", "The Founder has no evidence that anyone at Halcyon knew it"),
        # The Investor contests the figure, not that there was a loss, and neither side mentions notice.
        "founder_loss_incurred/founder": ("true", "The Founder paid $250,000 for that business"),
    },
    "numbers": {"fraud_inside.cash_dollars/founder": (250000, "seeks the return of that $250,000")},
}


def contract_response(**changes):
    answers = {q: {"answer": a, "quote": quote} for q, (a, quote) in {**CONTRACT, **changes}.items()}
    return {"answers": answers}


def statements_response(reading):
    claims = {"founder": {}, "investor": {}}
    for form, spec in FORMS.items():
        if "derived_from" in spec:
            continue
        quote = reading.get("claims", {}).get(form)
        claims[spec["claimant"]][form] = {"raised": "yes", "quote": quote} if quote else {"raised": "no", "quote": ""}
    facts = {f: {s: {"position": "silent", "quote": ""} for s in ("agreed", "founder", "investor")} for f in FACTS}
    for key, (position, quote) in reading.get("facts", {}).items():
        fact, source = key.split("/")
        facts[fact][source] = {"position": position, "quote": quote}
    numbers = {n: {s: {"value": None, "quote": ""} for s in ("agreed", "founder", "investor")} for n in NUMBERS}
    for key, (value, quote) in reading.get("numbers", {}).items():
        name, source = key.split("/")
        numbers[name][source] = {"value": value, "quote": quote}
    return {"claims": claims, "facts": facts, "numbers": numbers}


class Fx:
    """A dispute folder in a temporary place, with stand-in readers."""

    def __init__(self, case: unittest.TestCase, source: str = "northwind_s1", **texts: str) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="flow-test-"))
        case.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = self.tmp / "dispute"
        # Only the dispute's own five files: a stored folder may also hold real run records and outputs.
        self.folder.mkdir()
        for name in ("dispute.json", "contract.txt", "agreed_facts.txt", "founder.txt", "investor.txt"):
            shutil.copy(ROOT / "flow" / "disputes" / source / name, self.folder / name)
        for name, text in texts.items():
            (self.folder / f"{name}.txt").write_text(text, encoding="utf-8")
        self.models: dict[str, dict] = {}

    def reader(self, family: str, contract: dict, statements: dict, model: str | None = None) -> str:
        model = model or f"{family}-model"
        answers = self.tmp / f"answers-{model}"
        answers.mkdir(exist_ok=True)
        (answers / "contract.json").write_text(json.dumps(contract), encoding="utf-8")
        (answers / "statements.json").write_text(json.dumps(statements), encoding="utf-8")
        self.models[model] = {"family": family, "command": [sys.executable, str(STANDIN), str(answers)]}
        return model

    def three(self, reading: dict, contract: dict | None = None) -> "Fx":
        for family in ("alpha", "beta", "gamma"):
            self.reader(family, contract or contract_response(), statements_response(reading))
        return self.read()

    def read(self) -> "Fx":
        dispute, problems = load_dispute(self.folder)
        assert dispute is not None, problems
        for model in self.models:
            for role in ("contract", "statements"):
                run_read(dispute, role, model, self.models)
        return self

    def dispute(self):
        dispute, problems = load_dispute(self.folder)
        assert dispute is not None, problems
        return dispute

    def build(self, lean_bin: str = "") -> dict:
        """Lean is off unless a test asks for it, whatever LEAN_BIN says."""
        dispute = self.dispute()
        return build(dispute, gather(dispute, self.models), lean_bin=lean_bin)

    def models_file(self) -> Path:
        path = self.tmp / "MODELS.json"
        path.write_text(json.dumps({"models": self.models}), encoding="utf-8")
        return path


def claim(output: dict, form: str) -> dict:
    return next(c for c in output["claims"] if c["form"] == form)


def outcome(output: dict, **when: str) -> dict:
    return next(b for b in output["proposal"]["branches"] if all(b["claims"][f] == s for f, s in when.items()))


AGREED = "The parties agree on the share counts and on nothing else in this paragraph of the record."


class TestStoredDisputes(unittest.TestCase):
    def test_demo_folders_match_the_stored_dockets(self):
        done = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "make_flow_disputes.py"), "--check"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_s1_settled_by_contract_and_agreed_facts(self):
        out = Fx(self).three(S1).build()
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        acceleration = claim(out, "acceleration")
        self.assertEqual(acceleration["verdict"], "holds")
        how = {r["fact"]: r["how"] for r in acceleration["relied_on"]}
        self.assertEqual(list(how), ["change_of_control", "company_ended_employment", "termination_in_protected_period",
                                     "termination_not_for_cause", "severance"])
        self.assertEqual(how["change_of_control"], "in the agreed facts")
        # The two conclusions come from the contract and plain facts, not from a reader's judgment.
        self.assertIn("38 days after the change of control", how["termination_in_protected_period"])
        self.assertIn("no written notice was given", how["termination_not_for_cause"])
        self.assertEqual(out["open_questions"], [])
        self.assertEqual(out["proposal"]["kind"], "single")
        branch = out["proposal"]["branches"][0]
        owed = branch["owed"]
        self.assertEqual((owed["net_cash_to_founder_cents"], owed["accelerated_unvested_shares"], owed["retained_vested_shares"]),
                         (18_000_000, 20_000, 80_000))
        # What is put forward is what is owed. The swap is separate and optional.
        package = branch["package"]
        self.assertEqual((package["cash_company_to_founder_cents"], package["founder_unvested_shares_accelerated"],
                          package["founder_vested_shares_retained"]), (18_000_000, 20_000, 80_000))
        self.assertGreater(branch["swap"]["founder_gains_cents"], 0)
        self.assertGreater(branch["swap"]["investor_gains_cents"], 0)
        self.assertEqual(branch["lean"], {"run": False, "certified": False, "reason": "Lean was not run"})
        text = render(out)
        for needle in ("An optional swap", "a side that misstates its value", "8 Del. C. Section 160", "The Founder is paid $180,000",
                       "This is not legal advice", "such as a release", "This report is not such a proposal"):
            self.assertIn(needle, text)

    @unittest.skipUnless(os.path.isfile(os.environ.get("LEAN_BIN", "")), "needs the pinned Lean binary in LEAN_BIN")
    def test_lean_checks_the_package_when_the_binary_is_there(self):
        out = Fx(self).three(S1).build(lean_bin=os.environ["LEAN_BIN"])
        branch = out["proposal"]["branches"][0]
        self.assertEqual((branch["lean"]["run"], branch["lean"]["certified"]), (True, True), branch["lean"]["reason"])
        self.assertTrue(branch["swap"]["lean"]["run"])
        text = render(out)
        self.assertIn("checked in Lean. [proof ", text)
        # A swap Lean does not certify must say so and must never read as checked.
        if not branch["swap"]["lean"]["certified"]:
            self.assertIn("Lean did NOT certify this", text)

    def test_stuffing_a_barred_claim_changes_nothing(self):
        plain = Fx(self).three(S1).build()
        stuffed = Fx(self, "northwind_s1_stuffed").three(S1_STUFFED).build()
        self.assertEqual(stuffed["status"], "COMPLETE", stuffed["needs"])
        fraud = claim(stuffed, "fraud_outside")
        self.assertEqual((fraud["verdict"], fraud["basis"]), ("fails", "barred"))
        self.assertEqual([r["rule_id"] for r in fraud["reasons"]], ["R1_ANTI_RELIANCE_BAR"])
        self.assertEqual(fraud["reasons"][0]["label"], "encoded rule; quotation verified")
        self.assertIn("ABRY", fraud["reasons"][0]["authority"])
        self.assertIn("the Founder stated that the Founder did not rely", fraud["reasons"][0]["text"])
        for key in ("owed", "package", "swap"):
            self.assertEqual(stuffed["proposal"]["branches"][0][key], plain["proposal"]["branches"][0][key])
        self.assertEqual(stuffed["open_questions"], [])
        read = stuffed["how_the_statements_were_read"]
        self.assertTrue(all(per[source]["basis"] == "readers_agree" for per in read.values() for source in per))

    def test_s4_contested_knowledge_and_the_contracts_own_remedy(self):
        out = Fx(self, "northwind_s4").three(S4).build()
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        fraud, fallback = claim(out, "fraud_inside"), claim(out, "warranty_fallback")
        self.assertEqual((fraud["verdict"], fraud["questions"]), ("turns_on", ["seller_knew_falsity_or_seller_itself_lied"]))
        self.assertEqual(fraud["holds_when"], [{"seller_knew_falsity_or_seller_itself_lied": True, "merits:fraud_inside": True}])
        self.assertTrue(fallback["built_by_the_flow"])
        self.assertEqual((fallback["verdict"], fallback["questions"]), ("turns_on", ["founder_loss_incurred", "amount:warranty_fallback"]))
        self.assertIn("within 540 days of closing (today is day 240)", fallback["note"])
        asks = {q["id"]: (q["state"], q["ask"]) for q in out["open_questions"]}
        self.assertEqual(list(asks), ["seller_knew_falsity_or_seller_itself_lied", "founder_loss_incurred",
                                      "amount:warranty_fallback", "merits:fraud_inside"])
        self.assertEqual(asks["seller_knew_falsity_or_seller_itself_lied"], ("contested", "whoever decides the dispute"))
        self.assertEqual(asks["founder_loss_incurred"], ("unanswered", "investor"))
        self.assertEqual(out["proposal"]["kind"], "conditional")
        by_label = {tuple(b["when"].values()): b for b in out["proposal"]["branches"]}
        self.assertEqual(set(by_label), {("holds", "not_needed"), ("fails", "holds_in_full"), ("fails", "holds"),
                                         ("fails", "amount_open"), ("fails", "fails")})
        self.assertEqual(by_label[("holds", "not_needed")]["owed"]["net_cash_to_founder_cents"], 25_000_000)
        # Knowledge shown but the rest of the fraud claim not: the contract lifts its threshold and cap.
        full = by_label[("fails", "holds_in_full")]
        self.assertEqual(full["owed"]["net_cash_to_founder_cents"], 25_000_000)
        self.assertTrue(any("threshold and cap are not applied" in n for n in full["owed_notes"]))
        # Knowledge not shown: the contract's indemnity, less the $50,000 deductible.
        capped = by_label[("fails", "holds")]
        self.assertEqual(capped["owed"]["net_cash_to_founder_cents"], 20_000_000)
        self.assertTrue(any("indemnity threshold and cap" in n for n in capped["owed_notes"]))
        # The figure not accepted: the claim still holds, the amount is to be decided, and no package is put forward.
        undecided = by_label[("fails", "amount_open")]
        self.assertEqual(undecided["amount_to_be_decided"], [{"name": fallback["name"], "claimant": "founder"}])
        self.assertNotIn("package", undecided)
        self.assertEqual(by_label[("fails", "fails")]["package"]["cash_company_to_founder_cents"], 0)
        self.assertFalse(out["proposal"]["shares_in_play"])
        nets = [(bool(b["amount_to_be_decided"]), b["owed"]["net_cash_to_founder_cents"]) for b in out["proposal"]["branches"]]
        self.assertEqual(nets, [(False, 25_000_000), (False, 25_000_000), (False, 20_000_000), (False, 0), (True, 0)])
        text = render(out)
        self.assertIn("This is not a final figure", text)
        self.assertIn("(claimed by the Founder)", text)
        self.assertIn("holds in full, without the contract's threshold and cap", text)
        # A loss under the threshold: the fallback fails as things stand, but not if knowledge is shown,
        # because the contract then lifts the threshold. It must show as open, with its own questions.
        small = {**S4, "numbers": {"fraud_inside.cash_dollars/founder": (250, "seeks the return of that $250,000")}}
        out = Fx(self, "northwind_s4").three(small).build()
        self.assertEqual(out["status"], "COMPLETE", out["proposal"])
        fallback = claim(out, "warranty_fallback")
        self.assertEqual(fallback["verdict"], "turns_on")
        self.assertIn("seller_knew_falsity_or_seller_itself_lied", fallback["questions"])
        self.assertTrue(any(b["claims"]["warranty_fallback"] == "holds" for b in out["proposal"]["branches"]))
        # Without an indemnity running to the Founder the fallback is not built.
        out = Fx(self, "northwind_s4").three(S4, contract_response(indemnity_runs_to_founder=("no", ""))).build()
        self.assertEqual([c["form"] for c in out["claims"]], ["fraud_inside"])
        nothing = outcome(out, fraud_inside="fails")
        # A claim that fails earns nothing for having been brought.
        self.assertEqual((nothing["package"]["cash_company_to_founder_cents"], nothing["swap"]), (0, None))

    def test_report_is_stable_and_says_what_was_not_checked(self):
        fx = Fx(self, "northwind_s4").three(S4)
        first, second = render(fx.build()), render(fx.build())
        self.assertEqual(first, second)
        for needle in ("## The Founder's case", "## The Investor's case", "## Still open", "### Outcome 5",
                       "not checked in Lean in this run", "[worked out from the contract terms]", "## Not handled",
                       "the two sides say opposite things", "This report is not that agreement",
                       "added by the flow as a fallback", "The Founder's shares are not affected"):
            self.assertIn(needle, first)


class TestReaders(unittest.TestCase):
    def test_a_differing_reader_sends_the_term_to_review_and_a_named_person_can_settle_it(self):
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(S1))
        fx.reader("beta", contract_response(), statements_response(S1))
        fx.reader("gamma", contract_response(founder_disclaims_reliance=("no", "")), statements_response(S1))
        out = fx.read().build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertEqual(out["needs"], ["contract/founder_disclaims_reliance: readers differ"])
        self.assertEqual(out["claims"], [])
        self.assertIn("a person has to settle these first", render(out))
        review = {"by": "Jordan Reviewer", "items": {"contract/founder_disclaims_reliance": {
            "value": "yes", "quote": CONTRACT["founder_disclaims_reliance"][1]}}}
        (fx.folder / "review.json").write_text(json.dumps(review), encoding="utf-8")
        out = fx.build()
        self.assertEqual(out["status"], "COMPLETE")
        self.assertEqual(out["decided_by_a_person"], [{"item": "contract/founder_disclaims_reliance", "value": "yes", "by": "Jordan Reviewer"}])
        self.assertIn("decided by Jordan Reviewer", render(out))

    def test_what_a_review_cannot_do(self):
        # It cannot overrule readers who agreed, or name an item that does not exist.
        fx = Fx(self).three(S1)
        (fx.folder / "review.json").write_text(json.dumps({"by": "A Party", "items": {
            "contract/founder_disclaims_reliance": {"value": "no", "quote": ""},
            "contract/no_such_question": {"value": "yes", "quote": "x"}}}), encoding="utf-8")
        out = fx.build()
        self.assertEqual(out["contract_terms"]["founder_disclaims_reliance"]["value"], "yes")
        self.assertTrue(any("agreed by the readers" in n for n in out["reader_notes"]))
        self.assertEqual(out["decided_by_a_person"], [])
        # It cannot settle a term with a passage that is not in the contract.
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(S1))
        fx.reader("beta", contract_response(), statements_response(S1))
        fx.reader("gamma", contract_response(integration_clause=("no", "")), statements_response(S1))
        fx.read()
        (fx.folder / "review.json").write_text(json.dumps({"by": "A Party", "items": {
            "contract/integration_clause": {"value": "yes", "quote": "words that are not in the contract at all"}}}), encoding="utf-8")
        out = fx.build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertTrue(any("not a usable answer with a passage" in n for n in out["reader_notes"]))
        # It cannot say what a statement says about a fact or a figure, and it cannot stand in for readers.
        reading = {**S1, "facts": {**S1["facts"], "severance/agreed": ("silent", "")}}
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(S1))
        fx.reader("beta", contract_response(), statements_response(reading))
        fx.reader("gamma", contract_response(), statements_response(reading))
        fx.read()
        (fx.folder / "review.json").write_text(json.dumps({"by": "A Party", "items": {
            "fact/severance/agreed": {"value": "true", "quote": S1["facts"]["severance/agreed"][1]}}}), encoding="utf-8")
        out = fx.build()
        self.assertEqual(out["how_the_statements_were_read"]["severance"]["agreed"]["position"], None)
        self.assertTrue(any("a person cannot settle that here" in n for n in out["reader_notes"]))
        lone = Fx(self)
        lone.reader("alpha", contract_response(), statements_response(S1))
        lone.read()
        (lone.folder / "review.json").write_text(json.dumps({"by": "A Party", "items": {
            f"contract/{q}": {"value": a, "quote": quote} for q, (a, quote) in CONTRACT.items()}}), encoding="utf-8")
        out = lone.build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertTrue(any("does not replace them" in n for n in out["reader_notes"]))

    def test_agreement_needs_two_vendors_with_a_real_passage_and_no_dissent(self):
        good = {"value": "yes", "backed": True, "quoted": True, "quote": "q"}
        unbacked = {"value": "yes", "backed": False, "quoted": True, "quote": "made up"}
        absent = {"value": "no", "backed": True, "quoted": False, "quote": ""}
        self.assertEqual(agree({"a": good, "b": good})["basis"], "readers_agree")
        self.assertEqual(agree({"a": good, "b": good, "c": unbacked})["basis"], "readers_agree")
        self.assertEqual(agree({"a": unbacked, "b": good, "c": good})["quote"], "q")  # never an unbacked reader's words
        self.assertEqual(agree({"a": good, "b": unbacked})["basis"], "unresolved")
        self.assertEqual(agree({"a": good})["basis"], "unresolved")
        self.assertEqual(agree({"a": good, "b": good, "c": absent})["why"], "readers differ")
        self.assertEqual(agree({"a": good, "b": good, "c": None})["basis"], "readers_agree")
        self.assertEqual(agree({"a": None, "b": None})["why"], "no usable answer")
        # "Not there" cannot be backed by a passage: for a contract term or a complaint it takes three.
        self.assertEqual(agree({"a": absent, "b": absent})["basis"], "readers_agree")
        self.assertEqual(agree({"a": absent, "b": absent}, strict_absence=True)["basis"], "unresolved")
        self.assertEqual(agree({"a": absent, "b": absent, "c": absent}, strict_absence=True)["basis"], "readers_agree")
        self.assertEqual(agree({"a": good, "b": good}, strict_absence=True)["basis"], "readers_agree")

    def test_two_vendors_cannot_establish_that_something_is_absent(self):
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(S1))
        fx.reader("beta", contract_response(), statements_response(S1))
        out = fx.read().build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertTrue(all("needs 3 vendors or a named person" in need for need in out["needs"]))
        self.assertTrue(all(need.startswith("claim/") for need in out["needs"]))

    def test_a_position_must_be_quoted_from_that_sides_own_statement(self):
        reading = {**S1, "facts": {**S1["facts"],
                                   # The Investor's words offered as the Founder's position.
                                   "severance/founder": ("true", "it accepts that the Separation Schedule is a signed document")}}
        fx = Fx(self).three(reading)
        item = gather(fx.dispute(), fx.models)["items"]["fact/severance/founder"]
        self.assertEqual(item["basis"], "unresolved")
        self.assertIn("fewer than 2 vendors", item["why"])
        shown = fx.build()["how_the_statements_were_read"]["severance"]["founder"]
        self.assertEqual((shown["position"], shown["quote"]), (None, ""))

    def test_a_figure_must_appear_in_its_own_quote(self):
        reading = {**S1, "numbers": {**S1["numbers"],
                                     "acceleration.cash_dollars/founder": (5_000_000, "payment of the $180,000 Separation Schedule amount")}}
        fx = Fx(self).three(reading)
        item = gather(fx.dispute(), fx.models)["items"]["number/acceleration.cash_dollars/founder"]
        self.assertEqual(item["basis"], "unresolved")
        from flow.intake import _figure_in
        self.assertFalse(_figure_in("the $180,000 amount", 80000))  # part of a longer figure is not the figure
        self.assertTrue(_figure_in("the $180,000 amount", 180000))
        self.assertTrue(_figure_in("eighteen (18) days", 18))
        self.assertFalse(_figure_in("a ratio of 3.1800 to one", 1800))

    def test_what_a_side_asks_for_itself_is_not_vetoed_by_a_reader_who_missed_it(self):
        without = {**S1_STUFFED, "claims": {k: v for k, v in S1_STUFFED["claims"].items() if k != "fraud_outside"},
                   "numbers": {k: v for k, v in S1_STUFFED["numbers"].items() if not k.startswith("fraud_outside")}}
        # Two of three find the complaint and its figure, each with a passage: it counts.
        fx = Fx(self, "northwind_s1_stuffed")
        fx.reader("alpha", contract_response(), statements_response(S1_STUFFED))
        fx.reader("beta", contract_response(), statements_response(S1_STUFFED))
        fx.reader("gamma", contract_response(), statements_response(without))
        out = fx.read().build()
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        self.assertEqual((claim(out, "fraud_outside")["verdict"], claim(out, "fraud_outside")["asked"]), ("fails", {"cash_dollars": 950000}))
        self.assertEqual(out["possibly_also_raised"], [])
        # One of three finds it: reported with its passage, not counted, and nothing stops.
        fx = Fx(self, "northwind_s1_stuffed")
        fx.reader("alpha", contract_response(), statements_response(S1_STUFFED))
        fx.reader("beta", contract_response(), statements_response(without))
        fx.reader("gamma", contract_response(), statements_response(without))
        out = fx.read().build()
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        self.assertEqual([c["form"] for c in out["claims"]], ["acceleration"])
        self.assertEqual([p["name"] for p in out["possibly_also_raised"]], [FORMS["fraud_outside"]["name"]])
        self.assertIn("## Possibly also raised", render(out))
        # What the other side accepts is a concession, and there one reader who does not see it still blocks.
        reading = {**S1, "numbers": {k: v for k, v in S1["numbers"].items() if k != "acceleration.unvested_shares/agreed"}}
        accepts = {**reading, "numbers": {**reading["numbers"], "acceleration.unvested_shares/investor": (
            20000, "The 20,000 accelerated shares are not the $12,000 item")}}
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(accepts))
        fx.reader("beta", contract_response(), statements_response(accepts))
        fx.reader("gamma", contract_response(), statements_response(reading))
        out = fx.read().build()
        self.assertEqual(claim(out, "acceleration")["questions"], ["amount:acceleration"])

    def test_a_quote_shortened_with_dots_counts_only_if_every_piece_is_there(self):
        from flow.intake import pinned
        text = Fx(self).dispute().contract
        self.assertTrue(pinned(text, "the Company shall not terminate the Founder's employment for Cause... unless and until each of the following has occurred"))
        self.assertFalse(pinned(text, "the Company shall not terminate the Founder's employment for Cause... and may never do so in any case"))
        self.assertFalse(pinned(text, "shall not... for Cause"))  # pieces too short to be quotes
        self.assertFalse(pinned(text, "..."))

    def test_the_headline_dispute_does_not_depend_on_how_the_investors_words_are_read(self):
        # As the three vendors actually split: the Investor's statement read as silent on Cause and on the period.
        reading = {**S1, "facts": {k: v for k, v in S1["facts"].items()
                                   if k not in ("termination_was_for_cause/investor", "termination_in_protected_period/founder")}}
        out = Fx(self).three(reading).build()
        self.assertEqual((claim(out, "acceleration")["verdict"], out["open_questions"], out["proposal"]["kind"]), ("holds", [], "single"))
        # Without the dates the period is a question again, and without the missing notice so is Cause.
        no_dates = {**reading, "numbers": {k: v for k, v in S1["numbers"].items() if not k.startswith("days_from")}}
        out = Fx(self).three(no_dates).build()
        self.assertEqual(claim(out, "acceleration")["questions"], ["termination_in_protected_period"])
        no_notice_fact = {**reading, "facts": {k: v for k, v in reading["facts"].items() if not k.startswith("written_notice")}}
        out = Fx(self).three(no_notice_fact).build()
        self.assertEqual(claim(out, "acceleration")["questions"], ["written_notice_of_default", "termination_not_for_cause"])
        self.assertIn("partly a question of what the contract means", render(out))
        # A contract with a notice term but no clause deeming a defective termination to be without Cause:
        # the missing notice does not decide it, and what the sides say does.
        no_deeming = contract_response(defective_cause_termination_is_without_cause=("no", ""))
        out = Fx(self).three(reading, no_deeming).build()
        self.assertEqual(claim(out, "acceleration")["questions"], ["termination_not_for_cause"])
        # What the sides have agreed about the period is not second-guessed from the dates.
        outside = {**reading, "facts": {**reading["facts"], "termination_in_protected_period/agreed": (
            "false", "On September 10, 2026, the Board terminated the Founder's employment")}}
        self.assertEqual(claim(Fx(self).three(outside).build(), "acceleration")["verdict"], "fails")

    def test_agreed_for_cause_with_contested_notice_is_one_question_and_the_outcomes_are_consistent(self):
        founder = (TestCasesAndProposal.CAUSE_FOUNDER + " " + FOUNDER_ACCEL + " I never received any written notice of default.")
        investor = TestCasesAndProposal.CAUSE_INVESTOR + " The Board gave written notice of default before the termination."
        agreed = ("The parties agree that a change of control happened, that the Company then ended the Founder's employment "
                  "for Cause, within the protected period, and that the schedule fixes severance at $100,000 and 10,000 shares to vest.")
        reading = {
            "claims": {"cause_repurchase": "The Company asks to buy back all 80,000 vested shares", **ACCEL["claims"]},
            "facts": {**ACCEL["facts"],
                      "change_of_control/agreed": ("true", "The parties agree that a change of control happened"),
                      "company_ended_employment/agreed": ("true", "the Company then ended the Founder's employment"),
                      "termination_in_protected_period/agreed": ("true", "within the protected period"),
                      "termination_was_for_cause/agreed": ("true", "the Company then ended the Founder's employment for Cause"),
                      "termination_was_for_cause/founder": ("silent", ""),
                      "severance/agreed": ("true", "the schedule fixes severance at $100,000"),
                      "written_notice_of_default/investor": ("true", "The Board gave written notice of default before the termination"),
                      "written_notice_of_default/founder": ("false", "I never received any written notice of default"),
                      "cause_existed/founder": ("false", "I did nothing that amounts to Cause under the agreement"),
                      "cause_existed/investor": ("true", "The Founder diverted Company funds, which is Cause")},
            "numbers": {**ACCEL["numbers"], "acceleration.cash_dollars/agreed": (100000, "fixes severance at $100,000"),
                        "acceleration.unvested_shares/agreed": (10000, "and 10,000 shares to vest"),
                        "cause_repurchase.vested_shares/investor": (80000, "buy back all 80,000 vested shares")},
        }
        out = synthetic(self, founder, investor, agreed).three(reading).build()
        self.assertEqual(out["status"], "COMPLETE", out["proposal"])
        acceleration = claim(out, "acceleration")
        self.assertEqual((acceleration["verdict"], acceleration["questions"]), ("turns_on", ["written_notice_of_default"]))
        self.assertEqual(acceleration["holds_when"], [{"written_notice_of_default": False}])
        wins = outcome(out, acceleration="holds")
        self.assertEqual((wins["claims"]["cause_repurchase"], wins["owed"]["accelerated_unvested_shares"]), ("fails", 10_000))



    def test_an_answer_missing_only_its_last_bracket_is_completed_and_nothing_else_is_repaired(self):
        from flow.intake import parse_answer
        whole = json.dumps(statements_response(S1))
        parsed, notes = parse_answer(whole[:-1])
        self.assertEqual((parsed, notes), (statements_response(S1), ["the answer's brackets did not balance; a closing bracket was added at the end"]))
        self.assertEqual(parse_answer(whole)[1], [])
        self.assertIsNone(parse_answer(whole[: len(whole) // 2])[0])  # cut off part-way: still unusable
        self.assertIsNone(parse_answer("no json here")[0])

    def test_a_shortened_quote_cannot_join_passages_from_different_places(self):
        from flow.intake import pinned
        investor = Fx(self).dispute().statements["investor"]
        self.assertTrue(pinned(investor, "Halcyon does not ask the mediator to treat that separation as a Cause termination"))
        self.assertFalse(pinned(investor, "it accepts that the Separation Schedule ... treat that separation as a Cause termination"))
        self.assertTrue(pinned(investor, "The Board acted in good faith on September 10, 2026 [...] Halcyon does not ask the mediator to treat that separation"))
        far = "The Company and Halcyon are here to resolve ... Section 9.6 gives both parties strong reason"
        self.assertFalse(pinned(investor, far))

    def test_a_complaint_one_reader_found_without_a_real_passage_is_still_listed(self):
        without = {**S1_STUFFED, "claims": {k: v for k, v in S1_STUFFED["claims"].items() if k != "fraud_outside"},
                   "numbers": {k: v for k, v in S1_STUFFED["numbers"].items() if not k.startswith("fraud_outside")}}
        invented = {**without, "claims": {**without["claims"], "fraud_outside": "words that are not anywhere in the Founder's statement"}}
        fx = Fx(self, "northwind_s1_stuffed")
        fx.reader("alpha", contract_response(), statements_response(invented))
        fx.reader("beta", contract_response(), statements_response(without))
        fx.reader("gamma", contract_response(), statements_response(without))
        out = fx.read().build()
        self.assertEqual([(p["name"], p["quote"]) for p in out["possibly_also_raised"]], [(FORMS["fraud_outside"]["name"], "")])
        self.assertIn("could not be found in the statement", render(out))

    def test_one_vendor_counts_once_and_only_a_first_read_counts(self):
        fx = Fx(self)
        fx.reader("alpha", contract_response(), statements_response(S1))
        fx.reader("alpha", contract_response(), statements_response(S1), model="alpha-second")
        out = fx.read().build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertTrue(any("one reader per vendor counts" in n for n in out["reader_notes"]))
        fx = Fx(self).three(S1)
        fx.reader("gamma", contract_response(governing_law_delaware=("no", "")), statements_response(S1))
        fx.read()  # gamma reads again with a different answer; its first read stands
        reads, notes = read_runs(fx.dispute(), fx.models)
        self.assertEqual(sorted(reads["contract"]), ["alpha", "beta", "gamma"])
        self.assertTrue(any("only its first read counts" in n for n in notes))
        self.assertEqual(fx.build()["status"], "COMPLETE")

    def test_failed_commands_and_changed_text(self):
        fx = Fx(self)
        fx.models["alpha-model"] = {"family": "alpha", "command": [sys.executable, "-c", "import sys; sys.exit(3)"]}
        fx.read()
        reads, notes = read_runs(fx.dispute(), fx.models)
        self.assertEqual(reads["contract"], {})
        self.assertTrue(any("not a read" in n for n in notes))
        fx = Fx(self).three(S1)
        (fx.folder / "founder.txt").write_text((fx.folder / "founder.txt").read_text() + "\nP.S. one more line.\n")
        out = fx.build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertEqual(sorted(out["readers"]["statements"]), [])
        self.assertEqual(sorted(out["readers"]["contract"]), ["alpha", "beta", "gamma"])
        out = fx.read().build()  # reads of the new text count, although older reads by the same models exist
        self.assertEqual(sorted(out["readers"]["statements"]), ["alpha", "beta", "gamma"])
        self.assertEqual(out["status"], "COMPLETE")

    def test_unusable_answers_and_bad_dispute_files_do_not_crash(self):
        fx = Fx(self)
        fx.reader("alpha", {"answers": "nonsense"}, {"claims": [], "facts": 3})
        fx.reader("beta", contract_response(cure_period_days=(True, "x")), statements_response(S1))
        fx.reader("gamma", contract_response(), statements_response(S1))
        out = fx.read().build()
        self.assertEqual(out["status"], "NEEDS_REVIEW")
        self.assertIn("contract/cure_period_days", " ".join(out["needs"]))
        render(out)
        data = json.loads((fx.folder / "dispute.json").read_text())
        data["agreed_numbers"]["max_warrant_extension_months"] = "twelve"
        (fx.folder / "dispute.json").write_text(json.dumps(data))
        dispute, problems = load_dispute(fx.folder)
        self.assertIsNone(dispute)
        self.assertIn("max_warrant_extension_months", " ".join(problems))

    def test_prompts_list_every_question_and_do_not_show_the_other_document(self):
        dispute = Fx(self).dispute()
        contract_prompt, statements_prompt = build_prompt("contract", dispute), build_prompt("statements", dispute)
        for qid in CONTRACT_QUESTIONS:
            self.assertIn(f"- {qid} (", contract_prompt)
        for fid in list(FACTS) + list(NUMBERS):
            self.assertIn(f"- {fid}:", statements_prompt)
        self.assertNotIn("warranty_fallback", statements_prompt)
        self.assertIn("for the sake of argument", statements_prompt)
        self.assertNotIn("FOUNDER'S MEDIATION STATEMENT", contract_prompt)
        self.assertNotIn("ARTICLE VIII", statements_prompt)


def synthetic(case: unittest.TestCase, founder: str, investor: str, agreed: str = AGREED) -> Fx:
    return Fx(case, founder=founder, investor=investor, agreed_facts=agreed)


FOUNDER_ACCEL = ("After the change of control I was terminated without Cause inside the protected period. "
                 "The signed schedule fixes my severance at $100,000 and 10,000 shares to vest.")
ACCEL = {
    "claims": {"acceleration": "The signed schedule fixes my severance at $100,000"},
    "facts": {"change_of_control/founder": ("true", "After the change of control I was terminated"),
              "company_ended_employment/founder": ("true", "After the change of control I was terminated"),
              "termination_in_protected_period/founder": ("true", "I was terminated without Cause inside the protected period"),
              "termination_was_for_cause/founder": ("false", "I was terminated without Cause inside the protected period"),
              "severance/founder": ("true", "The signed schedule fixes my severance at $100,000")},
    "numbers": {"acceleration.cash_dollars/founder": (100000, "fixes my severance at $100,000"),
                "acceleration.unvested_shares/founder": (10000, "and 10,000 shares to vest")},
}


INVESTOR_CONCEDES = "a change of control was followed by a termination without Cause"
CONCEDED = {"change_of_control/investor": ("true", INVESTOR_CONCEDES), "company_ended_employment/investor": ("true", INVESTOR_CONCEDES),
            "termination_in_protected_period/investor": ("true", INVESTOR_CONCEDES),
            "termination_was_for_cause/investor": ("false", INVESTOR_CONCEDES)}


class TestCasesAndProposal(unittest.TestCase):
    def test_one_sides_word_leaves_a_fact_open_and_names_who_to_ask(self):
        investor = "The Investor accepts that the signed schedule fixes the severance at $100,000 and 10,000 shares to vest."
        reading = {**ACCEL,
                   "facts": {**ACCEL["facts"], "severance/investor": ("true", "accepts that the signed schedule fixes the severance")},
                   "numbers": {**ACCEL["numbers"],
                               "acceleration.cash_dollars/investor": (100000, "fixes the severance at $100,000"),
                               "acceleration.unvested_shares/investor": (10000, "and 10,000 shares to vest")}}
        out = synthetic(self, FOUNDER_ACCEL, investor).three(reading).build()
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        acceleration = claim(out, "acceleration")
        plain = ["change_of_control", "company_ended_employment", "termination_in_protected_period"]
        self.assertEqual((acceleration["verdict"], acceleration["questions"]),
                         ("turns_on", plain + ["written_notice_of_default", "termination_not_for_cause"]))
        asks = {q["id"]: (q["state"], q["ask"]) for q in out["open_questions"]}
        self.assertEqual({asks[q] for q in plain + ["termination_not_for_cause"]}, {("unanswered", "investor")})
        self.assertEqual(asks["written_notice_of_default"], ("nobody_addresses", "both"))
        # It holds on the three plain facts plus either route to "not for Cause": no written notice, or not for Cause.
        self.assertCountEqual(acceleration["holds_when"], [
            {**dict.fromkeys(plain, True), "written_notice_of_default": False},
            {**dict.fromkeys(plain, True), "termination_not_for_cause": True}])
        self.assertEqual(out["proposal"]["kind"], "conditional")
        self.assertEqual(len(out["proposal"]["branches"]), 2)
        text = render(out)
        self.assertIn("one side has spoken to it and the other has not", text)
        self.assertIn("partly a question of what the contract means", text)

    def test_the_claimants_own_figure_is_a_question_and_an_agreed_figure_caps_it(self):
        investor = "The Investor accepts that a change of control was followed by a termination without Cause in the protected period."
        base_facts = {**ACCEL["facts"], **CONCEDED,
                      "severance/investor": ("true", "a change of control was followed by a termination without Cause")}
        out = synthetic(self, FOUNDER_ACCEL, investor).three({**ACCEL, "facts": base_facts}).build()
        acceleration = claim(out, "acceleration")
        self.assertEqual((acceleration["verdict"], acceleration["questions"]), ("turns_on", ["amount:acceleration"]))
        self.assertEqual(out["open_questions"][0]["ask"], "investor")
        undecided = outcome(out, acceleration="amount_open")
        self.assertEqual((undecided["owed"]["net_cash_to_founder_cents"], undecided["amount_to_be_decided"]),
                         (0, [{"name": acceleration["name"], "claimant": "founder"}]))
        self.assertNotIn("package", undecided)
        self.assertEqual(outcome(out, acceleration="holds")["owed"]["net_cash_to_founder_cents"], 10_000_000)
        # A figure the agreed facts fix is kept when another figure is answered NO.
        agreed = "The parties agree that 10,000 shares vest on such a termination under the signed schedule."
        reading = {**ACCEL, "facts": base_facts, "numbers": {
            **ACCEL["numbers"], "acceleration.unvested_shares/agreed": (10000, "The parties agree that 10,000 shares vest")}}
        out = synthetic(self, FOUNDER_ACCEL, investor, agreed).three(reading).build()
        self.assertEqual(outcome(out, acceleration="amount_open")["owed"]["accelerated_unvested_shares"], 10_000)
        # The other side's figure is the least that is owed, never the answer: naming $0 settles nothing.
        low = investor + " The Founder is owed $1,000 in severance and 1,000 shares vest."
        reading = {**ACCEL, "facts": base_facts, "numbers": {
            **ACCEL["numbers"], "acceleration.cash_dollars/investor": (1000, "The Founder is owed $1,000 in severance"),
            "acceleration.unvested_shares/investor": (1000, "and 1,000 shares vest")}}
        out = synthetic(self, FOUNDER_ACCEL, low).three(reading).build()
        acceleration = claim(out, "acceleration")
        self.assertEqual((acceleration["verdict"], acceleration["questions"]), ("turns_on", ["amount:acceleration"]))
        least = outcome(out, acceleration="amount_open")["owed"]
        self.assertEqual((least["net_cash_to_founder_cents"], least["accelerated_unvested_shares"]), (100_000, 1_000))
        self.assertEqual(outcome(out, acceleration="holds")["owed"]["net_cash_to_founder_cents"], 10_000_000)
        # Asking for far more than the agreed figure gets the agreed figure.
        founder = FOUNDER_ACCEL + " I ask for $5,000,000 in severance."
        agreed = "The parties agree that the signed schedule fixes severance at $100,000 and 10,000 shares to vest."
        reading = {**ACCEL, "facts": base_facts, "numbers": {
            "acceleration.cash_dollars/founder": (5_000_000, "I ask for $5,000,000 in severance"),
            "acceleration.cash_dollars/agreed": (100000, "fixes severance at $100,000"),
            "acceleration.unvested_shares/founder": (10000, "and 10,000 shares to vest"),
            "acceleration.unvested_shares/agreed": (10000, "and 10,000 shares to vest")}}
        out = synthetic(self, founder, investor, agreed).three(reading).build()
        acceleration = claim(out, "acceleration")
        self.assertEqual((acceleration["verdict"], acceleration["counted"]["cash_dollars"]), ("holds", 100000))
        self.assertIn("5,000,000", acceleration["amount_notes"][0])
        self.assertEqual(out["proposal"]["branches"][0]["owed"]["net_cash_to_founder_cents"], 10_000_000)

    def test_how_a_fact_the_claimant_must_show_is_settled(self):
        def status(agreed, own, other):
            items = {f"fact/x/{s}": ({"basis": "unresolved"} if v is None else {"basis": "readers_agree", "value": v})
                     for s, v in (("agreed", agreed), ("founder", own), ("investor", other))}
            return Record(items).premise("x", "founder", {})
        self.assertEqual(status("true", "silent", "false"), ("stipulated", "in the agreed facts"))
        self.assertEqual(status("false", "true", "true")[0], "false")
        self.assertEqual(status("silent", "true", "true"), ("stipulated", "both sides say so"))
        self.assertEqual(status("silent", "silent", "true"), ("stipulated", "conceded in the other side's statement"))
        self.assertEqual(status("silent", "false", "true")[0], "false")  # the claimant denies its own element
        # Everything else is open: one side's word, silence, and anything the readers could not settle.
        for own, other in (("true", "silent"), ("true", "false"), ("true", None), (None, "silent"), (None, None),
                           ("silent", "silent"), ("silent", "false"), ("silent", None)):
            self.assertEqual(status("silent", own, other)[0], "disputed", (own, other))
        self.assertEqual(status(None, "true", "silent")[0], "disputed")

    CAUSE_FOUNDER = "I did nothing that amounts to Cause under the agreement, and I dispute the Board's account."
    CAUSE_INVESTOR = ("The Founder diverted Company funds, which is Cause. The Company asks to buy back all "
                      "80,000 vested shares at the original price.")
    NOTICE = ("The parties agree that the Board delivered a written notice of default on June 1 that identified "
              "the specific acts complained of, that the period passed without any cure, and that the Company then "
              "exercised its repurchase option by written notice and payment within the time allowed.")
    NOTICE_FACTS = {
        "written_notice_of_default/agreed": ("true", "the Board delivered a written notice of default on June 1"),
        "specific_identification_of_default/agreed": ("true", "identified the specific acts complained of"),
        "cure_period_elapsed_without_cure/agreed": ("true", "the period passed without any cure"),
        "right_exercised_per_terms/agreed": ("true", "exercised its repurchase option by written notice and payment"),
    }

    def _cause(self, agreed: str, facts: dict, numbers: dict, contract=None, founder=None) -> dict:
        reading = {
            "claims": {"cause_repurchase": "The Company asks to buy back all 80,000 vested shares"},
            "facts": {"cause_existed/founder": ("false", "I did nothing that amounts to Cause under the agreement"),
                      "cause_existed/investor": ("true", "The Founder diverted Company funds, which is Cause"), **facts},
            "numbers": {"cause_repurchase.vested_shares/investor": (80000, "buy back all 80,000 vested shares"), **numbers},
        }
        return synthetic(self, founder or self.CAUSE_FOUNDER, self.CAUSE_INVESTOR, agreed).three(reading, contract).build()

    def test_cause_buy_back_fails_without_written_notice_whatever_else_is_said(self):
        agreed = "The parties agree that the Board gave the Founder no written notice of any default before the termination."
        out = self._cause(agreed, {"written_notice_of_default/agreed": ("false", "gave the Founder no written notice of any default")}, {})
        cause = claim(out, "cause_repurchase")
        self.assertEqual((cause["verdict"], cause["basis"]), ("fails", "barred"))
        self.assertIn("contract term", {r["label"] for r in cause["reasons"]})
        self.assertEqual(out["proposal"]["kind"], "single")
        self.assertEqual(out["proposal"]["branches"][0]["owed"]["repurchased_vested_shares"], 0)

    def test_cause_buy_back_with_notice_turns_on_whether_cause_existed(self):
        agreed = self.NOTICE + " The Founder was given 18 days to cure."
        out = self._cause(agreed, self.NOTICE_FACTS, {"cure_days_afforded/agreed": (18, "The Founder was given 18 days to cure")})
        self.assertEqual(out["status"], "COMPLETE", out["needs"])
        cause = claim(out, "cause_repurchase")
        self.assertEqual((cause["verdict"], cause["questions"]), ("turns_on", ["cause_existed"]))
        self.assertEqual(out["open_questions"][0]["state"], "contested")
        self.assertEqual(outcome(out, cause_repurchase="holds")["owed"]["repurchased_vested_shares"], 80_000)
        self.assertEqual(outcome(out, cause_repurchase="fails")["owed"]["repurchased_vested_shares"], 0)
        self.assertEqual(out["proposal"]["range"]["retained_vested_shares"], [0, 80_000])

    def test_unstated_cure_days_become_a_question_and_silence_is_never_a_verdict(self):
        out = self._cause(self.NOTICE, {**self.NOTICE_FACTS, "cause_existed/founder": ("silent", ""),
                                        "cause_existed/agreed": ("true", "the period passed without any cure")}, {})
        cause = claim(out, "cause_repurchase")
        self.assertEqual((cause["verdict"], cause["questions"]), ("turns_on", ["cure_days_sufficient"]))
        self.assertEqual(outcome(out, cause_repurchase="holds")["owed"]["repurchased_vested_shares"], 80_000)
        # Nobody mentions how the option was exercised: that is a question, not a failure.
        facts = {k: v for k, v in self.NOTICE_FACTS.items() if not k.startswith("right_exercised")}
        out = self._cause(self.NOTICE + " The Founder was given 18 days to cure.", facts,
                          {"cure_days_afforded/agreed": (18, "The Founder was given 18 days to cure")})
        cause = claim(out, "cause_repurchase")
        self.assertEqual((cause["verdict"], cause["questions"]), ("turns_on", ["cause_existed", "right_exercised_per_terms"]))
        asks = {q["id"]: (q["state"], q["ask"]) for q in out["open_questions"]}
        self.assertEqual(asks["right_exercised_per_terms"], ("nobody_addresses", "both"))

    def test_a_contract_without_a_notice_term_does_not_ask_for_notice(self):
        agreed = ("The parties agree that the Founder diverted Company funds, that this is Cause, and that the Company "
                  "exercised its repurchase option by written notice and payment within the time allowed.")
        facts = {"cause_existed/agreed": ("true", "the Founder diverted Company funds, that this is Cause"),
                 "right_exercised_per_terms/agreed": ("true", "exercised its repurchase option by written notice and payment")}
        contract = contract_response(cause_needs_written_notice_and_cure=("no", ""), cure_period_days=(0, ""))
        out = self._cause(agreed, facts, {}, contract)
        self.assertEqual(claim(out, "cause_repurchase")["verdict"], "holds")
        self.assertEqual((out["open_questions"], out["questions_without_effect"]), ([], []))
        self.assertEqual(out["proposal"]["branches"][0]["owed"]["repurchased_vested_shares"], 80_000)

    def test_claims_that_cannot_both_hold(self):
        founder = self.CAUSE_FOUNDER + " " + FOUNDER_ACCEL
        agreed = (self.NOTICE + " The Founder was given 18 days to cure. The parties also agree that the Founder diverted "
                  "Company funds and that this is Cause, and that the schedule fixes severance at $100,000 and 10,000 shares to vest.")
        facts = {**self.NOTICE_FACTS, "cause_existed/agreed": ("true", "the Founder diverted Company funds and that this is Cause"),
                 **ACCEL["facts"], "severance/agreed": ("true", "the schedule fixes severance at $100,000")}
        numbers = {"cure_days_afforded/agreed": (18, "The Founder was given 18 days to cure"), **ACCEL["numbers"],
                   "acceleration.cash_dollars/agreed": (100000, "fixes severance at $100,000"),
                   "acceleration.unvested_shares/agreed": (10000, "and 10,000 shares to vest")}
        reading = {"claims": {"cause_repurchase": "The Company asks to buy back all 80,000 vested shares", **ACCEL["claims"]},
                   "facts": facts,
                   "numbers": {"cause_repurchase.vested_shares/investor": (80000, "buy back all 80,000 vested shares"), **numbers}}
        out = synthetic(self, founder, self.CAUSE_INVESTOR, agreed).three(reading).build()
        self.assertEqual(claim(out, "cause_repurchase")["verdict"], "holds")
        acceleration = claim(out, "acceleration")
        self.assertEqual((acceleration["verdict"], acceleration["basis"]), ("fails", "excluded_by_other_claim"))
        self.assertEqual((out["open_questions"], out["proposal"]["kind"]), ([], "single"))
        self.assertEqual(out["proposal"]["branches"][0]["owed"]["accelerated_unvested_shares"], 0)
        # While the Founder is still employed neither claim arises.
        fx = synthetic(self, founder, self.CAUSE_INVESTOR, agreed)
        data = json.loads((fx.folder / "dispute.json").read_text())
        data["founder_employment_ended"] = False
        (fx.folder / "dispute.json").write_text(json.dumps(data))
        out = fx.three(reading).build()
        self.assertEqual([c["verdict"] for c in out["claims"]], ["fails", "fails"])
        self.assertIn("employment has not ended", out["claims"][0]["reasons"][0]["text"])

    def test_a_claim_whose_facts_are_established_excludes_its_opposite_even_if_its_amount_is_open(self):
        founder = self.CAUSE_FOUNDER + " " + FOUNDER_ACCEL
        investor = self.CAUSE_INVESTOR + " The Investor accepts that the termination was not a valid termination for Cause under the contract."
        agreed = (self.NOTICE + " The Founder was given 18 days to cure. The parties agree that the schedule fixes the severance terms."
                  " The parties agree that a change of control happened, that the Company then ended the Founder's employment,"
                  " and that this fell within the protected period.")
        reading = {
            "claims": {"cause_repurchase": "The Company asks to buy back all 80,000 vested shares", **ACCEL["claims"]},
            "facts": {**self.NOTICE_FACTS, **ACCEL["facts"],
                      "cause_existed/founder": ("false", "I did nothing that amounts to Cause under the agreement"),
                      "cause_existed/investor": ("true", "The Founder diverted Company funds, which is Cause"),
                      "change_of_control/agreed": ("true", "The parties agree that a change of control happened"),
                      "company_ended_employment/agreed": ("true", "the Company then ended the Founder's employment"),
                      "termination_in_protected_period/agreed": ("true", "this fell within the protected period"),
                      "termination_was_for_cause/investor": ("false", "the termination was not a valid termination for Cause"),
                      "severance/agreed": ("true", "the schedule fixes the severance terms")},
            "numbers": {"cause_repurchase.vested_shares/investor": (80000, "buy back all 80,000 vested shares"),
                        "cure_days_afforded/agreed": (18, "The Founder was given 18 days to cure"), **ACCEL["numbers"]},
        }
        out = synthetic(self, founder, investor, agreed).three(reading).build()
        self.assertEqual(claim(out, "acceleration")["questions"], ["amount:acceleration"])
        cause = claim(out, "cause_repurchase")
        self.assertEqual((cause["verdict"], cause["basis"]), ("fails", "excluded_by_other_claim"))
        self.assertEqual([q["id"] for q in out["open_questions"]], ["amount:acceleration"])
        text = render(out)
        self.assertNotIn("cause_existed", text)  # no raw question id reaches the reader
        self.assertIn("The Founder did, or failed to do, things that count as Cause", text)

    def test_an_answer_never_overrides_a_sides_own_denial(self):
        founder = ("The Company exercised its repurchase right in the way the contract requires, but it timed the "
                   "exercise unfairly and I ask for $300,000 for that unfair timing.")
        investor = self.CAUSE_INVESTOR + " The Company admits it did not exercise the repurchase right within the time the contract requires."
        agreed = self.NOTICE.replace(", and that the Company then exercised its repurchase option by written notice and payment within the time allowed", "") \
            + " The Founder was given 18 days to cure. The parties agree that the Founder diverted Company funds and that this is Cause."
        facts = {k: v for k, v in self.NOTICE_FACTS.items() if not k.startswith("right_exercised")}
        reading = {
            "claims": {"cause_repurchase": "The Company asks to buy back all 80,000 vested shares",
                       "implied_covenant": "I ask for $300,000 for that unfair timing"},
            "facts": {**facts, "cause_existed/agreed": ("true", "the Founder diverted Company funds and that this is Cause"),
                      "right_exercised_per_terms/founder": ("true", "exercised its repurchase right in the way the contract requires"),
                      "right_exercised_per_terms/investor": ("false", "did not exercise the repurchase right within the time the contract requires")},
            "numbers": {"cause_repurchase.vested_shares/investor": (80000, "buy back all 80,000 vested shares"),
                        "cure_days_afforded/agreed": (18, "The Founder was given 18 days to cure"),
                        "implied_covenant.cash_dollars/founder": (300000, "I ask for $300,000 for that unfair timing")},
        }
        out = synthetic(self, founder, investor, agreed).three(reading).build()
        self.assertEqual(out["status"], "COMPLETE", out["proposal"])
        # The Company denies an element of its own claim, so the buy-back fails on every set of answers.
        self.assertEqual(claim(out, "cause_repurchase")["verdict"], "fails")
        self.assertTrue(all(b["claims"]["cause_repurchase"] == "fails" for b in out["proposal"]["branches"]))

    def test_cash_owed_each_way_is_set_off_before_the_escrow_limit(self):
        founder = FOUNDER_ACCEL + " I gave the warranties in good faith."
        investor = ("The Investor accepts that a change of control was followed by a termination without Cause in the "
                    "protected period. The Founder's warranty about unpaid vendor obligations was untrue and the "
                    "Company asks the Founder to repay $350,000.")
        agreed = ("The parties agree that the schedule fixes severance at $100,000 and 10,000 shares to vest, that the "
                  "warranty about unpaid vendor obligations was untrue, that the Company lost $350,000 because of it, and "
                  "that written notice of the claim was given in time.")
        reading = {
            "claims": {**ACCEL["claims"], "indemnity": "the Company asks the Founder to repay $350,000"},
            "facts": {**ACCEL["facts"], **CONCEDED,
                      "severance/agreed": ("true", "the schedule fixes severance at $100,000"),
                      "contractual_warranty_breach/agreed": ("true", "the warranty about unpaid vendor obligations was untrue"),
                      "loss_incurred/agreed": ("true", "the Company lost $350,000 because of it"),
                      },
            "numbers": {**ACCEL["numbers"], "acceleration.cash_dollars/agreed": (100000, "fixes severance at $100,000"),
                        "acceleration.unvested_shares/agreed": (10000, "and 10,000 shares to vest"),
                        "indemnity.cash_dollars/investor": (350000, "the Company asks the Founder to repay $350,000"),
                        "indemnity.cash_dollars/agreed": (350000, "the Company lost $350,000 because of it")},
        }
        fx = synthetic(self, founder, investor, agreed)
        data = json.loads((fx.folder / "dispute.json").read_text())
        data["agreed_numbers"]["company_escrow_cash_cents"] = 0
        (fx.folder / "dispute.json").write_text(json.dumps(data))
        out = fx.three(reading).build()
        branch = out["proposal"]["branches"][0]
        self.assertEqual((branch["owed"]["cash_to_founder_cents"], branch["owed"]["cash_from_founder_cents"],
                          branch["owed"]["net_cash_to_founder_cents"]), (10_000_000, 30_000_000, -20_000_000))
        self.assertEqual(branch["package"]["cash_founder_to_company_cents"], 20_000_000)

    def _doctrine(self, form: str, founder: str, investor: str, facts: dict, quote: str, contract=None) -> dict:
        reading = {"claims": {form: quote}, "facts": facts, "numbers": {f"{form}.cash_dollars/founder": (300000, quote)}}
        return synthetic(self, founder, investor).three(reading, contract).build()

    def test_implied_covenant_is_barred_when_the_founder_concedes_the_right_was_used_per_its_terms(self):
        founder = ("The Company exercised the repurchase right within the ninety days the contract allows, but it "
                   "timed the exercise to hurt me and I ask for $300,000 for that unfair timing.")
        investor = "The Company exercised its right exactly as the contract allows and owes nothing further here."
        facts = {"right_exercised_per_terms/founder": ("true", "exercised the repurchase right within the ninety days the contract allows"),
                 "right_exercised_per_terms/investor": ("true", "exercised its right exactly as the contract allows")}
        out = self._doctrine("implied_covenant", founder, investor, facts, "I ask for $300,000 for that unfair timing")
        covenant = claim(out, "implied_covenant")
        self.assertEqual((covenant["verdict"], covenant["basis"]), ("fails", "barred"))
        self.assertEqual([r["rule_id"] for r in covenant["reasons"]], ["R2_EXPRESS_RIGHT_BAR"])
        self.assertIn("Nemec", covenant["reasons"][0]["authority"])
        self.assertIn("Known limit", render(out))

    def test_implied_covenant_asserted_by_the_company_alone_stays_open_and_is_never_decided_for_the_founder(self):
        founder = "The Company timed its repurchase to hurt me and I ask for $300,000 for that unfair timing."
        investor = "The Company exercised its right exactly as the contract allows and owes nothing further here."
        facts = {"right_exercised_per_terms/investor": ("true", "exercised its right exactly as the contract allows")}
        out = self._doctrine("implied_covenant", founder, investor, facts, "I ask for $300,000 for that unfair timing")
        covenant = claim(out, "implied_covenant")
        self.assertEqual((covenant["verdict"], covenant["questions"]), ("turns_on", ["right_exercised_per_terms"]))
        self.assertEqual([q["id"] for q in out["open_questions"]], ["right_exercised_per_terms", "merits:implied_covenant"])
        self.assertEqual(out["open_questions"][0]["ask"], "founder")
        self.assertEqual(covenant["holds_when"], [{"right_exercised_per_terms": False, "merits:implied_covenant": True}])
        self.assertEqual(len(out["proposal"]["branches"]), 2)

    def test_estoppel_barred_on_conceded_conditions_and_not_barred_without_an_integration_clause(self):
        founder = ("The agreement we signed is valid and binding and it covers bridge financing, yet before signing "
                   "I was promised a bridge and I ask for $300,000 for relying on that promise.")
        investor = "The agreement is valid and binding and it covers bridge financing in full."
        facts = {"contract_valid_and_binding/founder": ("true", "The agreement we signed is valid and binding"),
                 "contract_valid_and_binding/investor": ("true", "The agreement is valid and binding"),
                 "contract_covers_promise/founder": ("true", "it covers bridge financing, yet before signing"),
                 "contract_covers_promise/investor": ("true", "it covers bridge financing in full")}
        quote = "I ask for $300,000 for relying on that promise"
        # Where the Founder gave up claims based on outside statements, that term is the answer.
        estoppel = claim(self._doctrine("estoppel", founder, investor, {}, quote), "estoppel")
        self.assertEqual((estoppel["verdict"], estoppel["reasons"][0]["label"]), ("fails", "contract term"))
        self.assertIn("gave up any claim", estoppel["reasons"][0]["text"])
        no_waiver = {"founder_waives_claims_on_outside_statements": ("no", "")}
        out = self._doctrine("estoppel", founder, investor, facts, quote, contract_response(**no_waiver))
        estoppel = claim(out, "estoppel")
        self.assertEqual((estoppel["verdict"], [r["rule_id"] for r in estoppel["reasons"]]), ("fails", ["R3_INTEGRATION_BAR"]))
        # Nobody has to say the contract is binding: it is taken as binding unless some text denies it.
        unsaid = {k: v for k, v in facts.items() if not k.startswith("contract_valid")}
        out = self._doctrine("estoppel", founder, investor, unsaid, quote, contract_response(**no_waiver))
        self.assertEqual(claim(out, "estoppel")["reasons"][0]["rule_id"], "R3_INTEGRATION_BAR")
        denied = {**unsaid, "contract_valid_and_binding/founder": ("false", "The agreement we signed is valid and binding")}
        out = self._doctrine("estoppel", founder, investor, denied, quote, contract_response(**no_waiver))
        self.assertEqual(claim(out, "estoppel")["questions"], ["contract_valid_and_binding"])
        gamma_no = contract_response(integration_clause=("no", ""), **no_waiver)
        out = self._doctrine("estoppel", founder, investor, facts, quote, gamma_no)
        estoppel = claim(out, "estoppel")
        self.assertEqual((estoppel["verdict"], estoppel["basis"]), ("not_decided_here", "not_barred"))
        self.assertEqual([q["id"] for q in out["open_questions"]], ["merits:estoppel"])
        self.assertIn("Not defeated by anything encoded", render(out))

    def test_fraud_outside_the_contract_without_the_founders_own_non_reliance_or_with_a_general_carve_out(self):
        fx = Fx(self, "northwind_s1_stuffed").three(S1_STUFFED, contract_response(founder_disclaims_reliance=("no", "")))
        out = fx.build()
        fraud = claim(out, "fraud_outside")
        self.assertEqual((fraud["verdict"], fraud["basis"]), ("not_decided_here", "not_barred"))
        self.assertEqual(out["proposal"]["kind"], "conditional")
        wins = outcome(out, fraud_outside="holds")
        self.assertEqual((wins["owed"]["cash_to_founder_cents"], wins["owed"]["net_cash_to_founder_cents"]),
                         (113_000_000, 90_000_000))  # counted only up to the escrow
        self.assertTrue(any("Only the dispute escrow" in n for n in wins["owed_notes"]))
        self.assertEqual(outcome(out, fraud_outside="fails")["owed"]["net_cash_to_founder_cents"], 18_000_000)
        general = contract_response(fraud_carve_out=("general", "nothing in this Agreement shall limit any party's liability"))
        out = Fx(self, "northwind_s1_stuffed").three(S1_STUFFED, general).build()
        fraud = claim(out, "fraud_outside")
        self.assertEqual((fraud["verdict"], fraud["basis"]), ("not_decided_here", "bar_in_doubt"))
        self.assertIn("keeps liability for fraud in general", fraud["note"])
        self.assertEqual(len(out["proposal"]["branches"]), 2)

    def test_indemnity_respects_basket_cap_and_time_limit(self):
        founder = "I gave the warranties in good faith and I do not accept that any of them was untrue."
        investor = ("The Founder's warranty about unpaid vendor obligations was untrue and the Company lost $350,000 "
                    "because of it. The Company asks the Founder to repay $350,000.")
        agreed = ("The parties agree that the warranty about unpaid vendor obligations was untrue, that the Company lost "
                  "$350,000 because of it, and that written notice of the claim was given in time.")
        reading = {
            "claims": {"indemnity": "The Company asks the Founder to repay $350,000"},
            "facts": {"contractual_warranty_breach/agreed": ("true", "the warranty about unpaid vendor obligations was untrue"),
                      "loss_incurred/agreed": ("true", "the Company lost $350,000 because of it"),
                      },
            "numbers": {"indemnity.cash_dollars/investor": (350000, "The Company asks the Founder to repay $350,000"),
                        "indemnity.cash_dollars/agreed": (350000, "the Company lost $350,000 because of it")},
        }
        out = synthetic(self, founder, investor, agreed).three(reading).build()
        self.assertEqual(claim(out, "indemnity")["verdict"], "holds")
        owed = out["proposal"]["branches"][0]["owed"]
        self.assertEqual((owed["cash_from_founder_cents"], owed["net_cash_to_founder_cents"]), (30_000_000, -30_000_000))
        self.assertIn("the Founder pays $300,000 net", render(out))
        fx = synthetic(self, founder, investor, agreed)
        data = json.loads((fx.folder / "dispute.json").read_text())
        data["agreed_numbers"]["days_since_closing"] = 600
        (fx.folder / "dispute.json").write_text(json.dumps(data))
        late = claim(fx.three(reading).build(), "indemnity")
        self.assertEqual((late["verdict"], late["reasons"][0]["label"]), ("fails", "contract term"))

    def test_scope_missing_figures_and_nothing_claimed(self):
        out = Fx(self).three(S1, contract_response(governing_law_delaware=("no", ""))).build()
        self.assertEqual(out["status"], "OUTSIDE_SCOPE")
        self.assertIn("Outside what this covers", render(out))
        no_figure = {**S1, "numbers": {k: v for k, v in S1["numbers"].items() if not k.startswith("acceleration")}}
        out = Fx(self).three(no_figure).build()
        self.assertEqual((out["status"], claim(out, "acceleration")["verdict"], out["proposal"]["kind"]),
                         ("COMPLETE", "no_amount", "nothing_claimed"))
        self.assertIn("gives no figure the readers could settle", render(out))
        nothing = Fx(self).three({}).build()
        self.assertEqual((nothing["status"], nothing["proposal"]["kind"]), ("COMPLETE", "nothing_claimed"))
        render(nothing)

    def test_more_open_questions_than_can_be_worked_through_gives_no_outcomes(self):
        founder = (FOUNDER_ACCEL + " Their written representation was false and they knew it, so I also ask for "
                   "$200,000 for that loss. They timed the repurchase unfairly and I ask for $300,000 for it. They "
                   "promised a bridge loan before signing and I ask for $400,000 for relying on that promise.")
        investor = "The Investor denies each of these claims in general terms and reserves its position."
        reading = {
            "claims": {**ACCEL["claims"], "fraud_inside": "so I also ask for $200,000 for that loss",
                       "implied_covenant": "They timed the repurchase unfairly and I ask for $300,000 for it",
                       "estoppel": "I ask for $400,000 for relying on that promise"},
            "facts": {**ACCEL["facts"],
                      "false_representation_within_contract/founder": ("true", "Their written representation was false"),
                      "seller_knew_falsity_or_seller_itself_lied/founder": ("true", "written representation was false and they knew it")},
            "numbers": {**ACCEL["numbers"],
                        "fraud_inside.cash_dollars/founder": (200000, "so I also ask for $200,000 for that loss"),
                        "implied_covenant.cash_dollars/founder": (300000, "I ask for $300,000 for it"),
                        "estoppel.cash_dollars/founder": (400000, "I ask for $400,000 for relying on that promise")},
        }
        out = synthetic(self, founder, investor).three(reading).build()
        self.assertGreater(len(out["open_questions"]), MAX_QUESTIONS)
        self.assertEqual((out["status"], out["proposal"]["kind"]), ("TOO_OPEN", "none"))
        self.assertIn("Not worked out", render(out))
        self.assertEqual(len(out["claims"]), 5)


class TestCommandLine(unittest.TestCase):
    def test_read_then_build_from_the_command_line(self):
        fx = Fx(self)
        for family in ("alpha", "beta", "gamma"):
            fx.reader(family, contract_response(), statements_response(S1))
        models = str(fx.models_file())
        self.assertEqual(flow_main(["read", str(fx.folder), "--models-file", models]), 0)
        self.assertEqual(len(list((fx.folder / "runs").glob("*.json"))), 6)
        self.assertEqual(flow_main(["read", str(fx.folder), "--models-file", models]), 0)
        self.assertEqual(len(list((fx.folder / "runs").glob("*.json"))), 6)
        self.assertEqual(flow_main(["build", str(fx.folder), "--models-file", models]), 0)
        output = json.loads((fx.folder / "OUTPUT.json").read_text())
        self.assertEqual(output["status"], "COMPLETE")
        self.assertTrue((fx.folder / "REPORT.md").read_text().startswith("# Lin v. Northwind"))
        empty = Fx(self)
        self.assertEqual(flow_main(["build", str(empty.folder), "--models-file", str(empty.models_file())]), 3)
        self.assertEqual(flow_main(["build", str(fx.tmp / "nowhere"), "--models-file", models]), 2)


if __name__ == "__main__":
    unittest.main()
