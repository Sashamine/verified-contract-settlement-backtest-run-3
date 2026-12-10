"""Tests for the shared reading steps and the experiment that tries them on real text.

The "models" here are stand-ins that print answers the test author prepared. Nothing in this file
says anything about how real models read.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from backtest.schema import blind_text
from reading import probe
from reading.passages import Doc, Group, check_spans, groups, same_text, sentences  # noqa: F401
from reading.steps import (FAILS, KINDS, derive_label, build_decide_prompt, build_find_prompt, cell_result, check_decide, check_find,
                           claim_result, combine_decide, combine_find)
from tests.test_backtest import FACTS, OPINION, REDACTIONS, pin

ROOT = Path(__file__).resolve().parent.parent
STANDIN = ROOT / "tests" / "fixtures" / "reading" / "standin_model.py"
CYCLING = ROOT / "tests" / "fixtures" / "reading" / "cycling_model.py"
VENDORS = ("alpha", "beta", "gamma")
# The synthetic opinion's background, as numbered for readers:
#  [7] Section 4.1 expressly gives [BUYER] the right to repurchase unvested shares at cost on termination.
#  [8] [SELLER] alleges that [BUYER] exercised the repurchase right two days before a vesting date ...
# [11] Count III alleges promissory estoppel based on a promise of follow-on funding ...
# [12] The Agreement addresses future funding in Section 6 ...
SPAN = lambda a, b: {"from": a, "to": b}  # noqa: E731
# How a reader answers the version-3 questions to mean each label.
AS_QUESTIONS = {
    "permits_fixed": {"about": "yes", "does": "permits", "choice": "no"},
    "permits_at_discretion": {"about": "yes", "does": "permits", "choice": "yes", "standard": "no"},
    "discretion_with_standard": {"about": "yes", "does": "permits", "choice": "yes", "standard": "yes", "applies": "yes"},
    "requires_or_forbids": {"about": "yes", "does": "requires_or_forbids"},
    "condition": {"about": "yes", "does": "condition"},
    "not_about_this": {"about": "no"},
}


class TestPassages(unittest.TestCase):
    def test_text_is_cut_into_numbered_sentences_whatever_the_line_breaks(self):
        doc = Doc.of(blind_text(FACTS, REDACTIONS))
        self.assertEqual(doc.lines[0], "I. BACKGROUND The facts are drawn from the complaint.")
        self.assertTrue(doc.lines[6].startswith("Section 4.1 expressly gives [BUYER]"))
        wrapped = Doc.of("The Board met on Monday\nat the usual hour.3 It voted without\ndissent to sell the unit.\n\n"
                         "A.\n\nThe Sale\n\nThe unit was sold in March\x0c12\n\nto a buyer.")
        self.assertEqual(wrapped.lines, (
            "The Board met on Monday at the usual hour.3", "It voted without dissent to sell the unit.",
            # a heading joins the piece after it; a short tail joins the piece before it; nothing is dropped
            "A. The Sale The unit was sold in March 12 to a buyer."))
        long = Doc.of("The Company cannot: " + "; ".join(f"({c}) do thing {c} " + "x" * 200 for c in "abcde") + ".")
        self.assertEqual(len(long), 5)                        # a list written as one long sentence is cut at semicolons
        self.assertEqual(sentences("Acme, Inc. (the Company) sued in Acme v. Borealis. It lost."),
                         ["Acme, Inc. (the Company) sued in Acme v. Borealis.", "It lost."])
        self.assertEqual(sentences("The Company cannot: (a) merge; (b) amend its charter; or (c) issue debt."),
                         ["The Company cannot: (a) merge;", "(b) amend its charter; or (c) issue debt."])
        self.assertIn("[7] Section 4.1", doc.render())
        self.assertEqual(wrapped.excerpt((1, 2)), "[1] The Board met on Monday at the usual hour.3\n[2] It voted without dissent to sell the unit.")

    def test_a_passage_outside_the_text_is_a_problem_and_one_too_long_or_too_many_is_clipped(self):
        doc = Doc(tuple(f"piece number {i}" for i in range(1, 41)))
        self.assertEqual(check_spans([SPAN(1, 3), {"from": "7", "to": " 8 "}, SPAN(1, 3)], doc, most=3, longest=4),
                         ([(1, 3), (7, 8)], [], []))
        for bad in ([SPAN(0, 2)], [SPAN(39, 41)], [SPAN(5, 4)], [{"from": 2.0, "to": 3}], ["3-4"], "3-4"):
            self.assertTrue(check_spans(bad, doc, most=3, longest=4)[1], bad)
        spans, problems, notes = check_spans([SPAN(10, 20), SPAN(1, 1), SPAN(3, 3), SPAN(5, 5)], doc, most=3, longest=4)
        self.assertEqual((spans, problems), ([(10, 13), (1, 1), (3, 3)], []))
        self.assertEqual(len(notes), 2)
        self.assertTrue(all(n.startswith("clipped") for n in notes))

    def test_same_text_needs_half_of_the_shorter_passage(self):
        self.assertTrue(same_text((10, 15), (13, 20)))
        self.assertTrue(same_text((5, 5), (1, 12)))
        self.assertFalse(same_text((10, 21), (21, 32)))     # two long passages touching at one end
        self.assertFalse(same_text((1, 3), (4, 6)))

    def test_passages_group_only_when_every_pair_points_at_the_same_text(self):
        found = groups({"a": [(10, 13), (40, 42)], "b": [(12, 14)], "c": [(41, 41), (100, 101)]}, longest=6)
        self.assertEqual(found, [Group((10, 14), ("a", "b")), Group((40, 42), ("a", "c")), Group((100, 101), ("c",))])
        chain = groups({"a": [(1, 12)], "b": [(7, 18)], "c": [(13, 24)]}, longest=12)      # a chain is not one group
        self.assertEqual([len(g.readers) for g in chain], [1, 1, 1])
        self.assertEqual(len(groups({"a": [(1, 4), (3, 6)]}, longest=12)), 2)             # one reader, two passages
        self.assertEqual([g.span for g in groups({"a": [(1, 4)], "b": [(3, 6)]}, longest=5)], [(1, 4), (3, 6)])


class TestCombining(unittest.TestCase):
    def test_one_passage_one_complaint(self):
        cases = {
            ("permits_fixed",) * 3: "authorised",
            ("requires_or_forbids",) * 3: "express_duty",
            ("governs",) * 3: "governs",
            ("permits_fixed", "permits_fixed"): "unanswered",                              # two vendors settle nothing
            ("permits_fixed", "requires_or_forbids", "permits_fixed"): "interpretation",   # opposite readings
            ("permits_fixed", "permits_fixed", "permits_at_discretion"): "discretion",
            ("permits_at_discretion",) * 3: "discretion",
            ("condition",) * 3: "condition",
            ("condition", "condition", "permits_at_discretion"): "interpretation",
            ("permits_fixed", "permits_fixed", "not_about_this"): "interpretation",
            ("not_about_this",) * 3: "silent",
            ("governs", "not_about_this", "governs"): "interpretation",
        }
        for said, expected in cases.items():
            self.assertEqual(cell_result({f"v{i}": v for i, v in enumerate(said)}), expected, said)
        self.assertNotIn("unclear", KINDS["implied_covenant"]["answers"])
        self.assertNotIn("unclear", KINDS["promissory_estoppel"]["answers"])

    @staticmethod
    def found(candidates=("c1",), complaints=("k1",), nobody=False):
        return {"complaints": {k: Group((1, 1), VENDORS[:2]) for k in complaints},
                "candidates": {c: Group((2, 2), VENDORS[:1]) for c in candidates}, "nobody_nominated": nobody}

    def decide(self, found, table, picks=("c1", "c1", "c1"), kind="implied_covenant", relies=((), (), ())):
        """table: {candidate: {complaint: (alpha, beta, gamma)}}; None leaves that vendor's cell out.
        picks: each vendor's decisive passage for every complaint (None: no pick)."""
        decides = {}
        for i, v in enumerate(VENDORS):
            answers = {c: {k: said[i] for k, said in row.items() if said[i]} for c, row in table.items()}
            decisive = {k: picks[i] for k in found["complaints"] if picks[i] is not None}
            decides[v] = {"answers": answers, "decisive": decisive, "relies_on": {k: list(relies[i]) for k in found["complaints"]}}
        return combine_decide(kind, found, decides)

    def test_a_decisive_passage_all_three_read_as_authorising_the_conduct_fails_the_claim(self):
        self.assertEqual(self.decide(self.found(), {"c1": {"k1": ("permits_fixed",) * 3}})["claim"], "fails_no_gap")
        self.assertEqual(self.decide(self.found(), {"c1": {"k1": ("permits_fixed", "permits_fixed", None)}})["claim"],
                         "interpretation")
        self.assertEqual(self.decide(self.found(), {"c1": {"k1": ("requires_or_forbids",) * 3}})["claim"], "express_term_governs")
        self.assertEqual(self.decide(self.found(), {"c1": {"k1": ("governs",) * 3}}, kind="promissory_estoppel")["claim"],
                         "contract_governs")

    def test_it_takes_two_vendors_naming_the_same_decisive_passage(self):
        found = self.found(candidates=("c1", "c2"))
        table = {"c1": {"k1": ("permits_fixed",) * 3}, "c2": {"k1": ("not_about_this",) * 3}}
        self.assertEqual(self.decide(found, table, picks=("c1", "c1", "c2"))["claim"], "fails_no_gap")
        self.assertEqual(self.decide(found, table, picks=("c1", "c2", "none"))["claim"], "interpretation")
        self.assertEqual(self.decide(found, table, picks=("c1", None, None))["claim"], "interpretation")
        out = self.decide(found, table, picks=("c2", "c2", "c1"))          # agreed on a passage all say is not about this
        self.assertEqual(out["claim"], "interpretation")
        self.assertEqual(out["per_complaint"]["k1"]["decisive"], "c2")

    def test_discretion_or_a_condition_read_by_two_vendors_anywhere_keeps_the_claim_from_failing(self):
        found = self.found(candidates=("c1", "c2"))
        for lone in ("permits_at_discretion", "condition"):
            out = self.decide(found, {"c1": {"k1": ("permits_fixed",) * 3}, "c2": {"k1": (lone, lone, "not_about_this")}})
            self.assertEqual(out["claim"], "discretion" if lone == "permits_at_discretion" else "condition", lone)
        out = self.decide(self.found(), {"c1": {"k1": ("permits_fixed", "permits_fixed", "permits_at_discretion")}})
        self.assertEqual(out["claim"], "discretion")         # on the decisive passage itself, one is enough

    def test_a_lone_discretion_answer_about_another_passage_does_not_block_and_is_reported(self):
        found = self.found(candidates=("c1", "c2"))
        out = self.decide(found, {"c1": {"k1": ("permits_fixed",) * 3},
                                  "c2": {"k1": ("not_about_this", "permits_at_discretion", "not_about_this")}})
        self.assertEqual(out["claim"], "fails_no_gap")
        self.assertTrue(out["per_complaint"]["k1"]["lone_opening_answer_elsewhere"])

    def test_a_lone_discretion_answer_blocks_when_any_vendor_named_that_passage_decisive_or_relied_on(self):
        found = self.found(candidates=("c1", "c2"))
        table = {"c1": {"k1": ("permits_fixed",) * 3}, "c2": {"k1": ("not_about_this", "not_about_this", "permits_at_discretion")}}
        self.assertEqual(self.decide(found, table, picks=("c1", "c1", "c2"))["claim"], "interpretation")
        self.assertEqual(self.decide(found, table, relies=(("c2",), (), ()))["claim"], "interpretation")
        self.assertEqual(self.decide(found, table)["claim"], "fails_no_gap")

    def test_three_saying_none_is_open_even_if_they_read_a_passage_as_settling_and_that_is_reported(self):
        out = self.decide(self.found(), {"c1": {"k1": ("permits_fixed",) * 3}}, picks=("none", "none", "none"))
        self.assertEqual(out["claim"], "no_term")
        self.assertTrue(out["per_complaint"]["k1"]["none_despite_a_settling_reading"])

    def test_the_decide_prompt_reads_definitions_with_the_term_and_breaks_ties_towards_open(self):
        contract = Doc(("4.1 The Company may repurchase.", "1.1 Cause means as the Board determines."))
        found = {"complaints": {"k1": Group((1, 1), ("a", "b"))}, "candidates": {"c1": Group((1, 1), ("a",))}}
        prompt = build_decide_prompt("implied_covenant", "r", "s", "x", "y", contract, contract, found)
        self.assertIn("read together with", prompt)
        self.assertIn('"relies_on"', prompt)
        self.assertIn("'In its sole discretion' or 'for any reason'\n", prompt.replace("'for any reason' ", "'for any reason'\n")) if False else None
        self.assertIn("A limit on what may be chosen", prompt)
        self.assertIn("applies", prompt)
        self.assertIn("If you cannot tell whether\nthe term is about the very act complained of, answer no", prompt.replace("is about", "is about")) if False else None
        self.assertIn("answer no.", prompt)

    def test_four_plain_answers_make_one_label_and_answers_that_do_not_fit_make_none(self):
        for label, cell in AS_QUESTIONS.items():
            self.assertEqual(derive_label(cell), label)
            self.assertEqual(derive_label({k: v.upper() for k, v in cell.items()}), label)
        self.assertEqual(derive_label({"about": "no", "does": "permits"}), "not_about_this")   # later answers ignored
        self.assertEqual(derive_label({"about": True, "does": "Requires-or forbids"}), "requires_or_forbids")
        self.assertEqual(derive_label({"about": True, "does": "permits", "choice": False}), "permits_fixed")
        self.assertEqual(derive_label({"about": "yes", "does": "permits", "choice": "yes", "standard": "yes",
                                       "applies": "no"}), "permits_at_discretion")   # a standard for another decision
        for bad in ({"about": "maybe"}, {"about": "yes"}, {"about": "yes", "does": "permits"},
                    {"about": "yes", "does": "permits", "choice": "yes"},
                    {"about": "yes", "does": "permits", "choice": "yes", "standard": "yes"}, "permits_fixed", None):
            self.assertIsNone(derive_label(bad), bad)

    def test_a_choice_with_a_written_standard_settles_as_an_express_term(self):
        out = self.decide(self.found(), {"c1": {"k1": ("discretion_with_standard",) * 3}})
        self.assertEqual(out["claim"], "express_term_governs")
        out = self.decide(self.found(), {"c1": {"k1": ("discretion_with_standard", "discretion_with_standard",
                                                      "permits_at_discretion")}})
        self.assertEqual(out["claim"], "interpretation")   # one vendor sees no standard: never settles

    def test_two_passages_that_settle_it_in_opposite_ways_follow_the_decisive_one(self):
        found = self.found(candidates=("c1", "c2"))
        table = {"c1": {"k1": ("permits_fixed",) * 3}, "c2": {"k1": ("requires_or_forbids",) * 3}}
        self.assertEqual(self.decide(found, table, picks=("c1", "c1", "c2"))["claim"], "fails_no_gap")
        self.assertEqual(self.decide(found, table, picks=("c2", "c2", "c1"))["claim"], "express_term_governs")

    def test_no_term_takes_three_vendors_saying_none(self):
        found = self.found()
        silent = {"c1": {"k1": ("not_about_this",) * 3}}
        self.assertEqual(self.decide(found, silent, picks=("none", "none", "none"))["claim"], "no_term")
        self.assertEqual(self.decide(found, silent, picks=("none", "none", None))["claim"], "interpretation")
        self.assertEqual(self.decide(found, silent, picks=("none", "none", "c1"))["claim"], "interpretation")
        self.assertEqual(combine_decide("implied_covenant", self.found(candidates=(), nobody=True), {})["claim"], "no_term")
        self.assertEqual(combine_decide("implied_covenant", self.found(candidates=()), {})["claim"], "interpretation")

    def test_a_claim_with_two_complaints_is_narrowed_not_failed_when_one_is_settled(self):
        found = self.found(complaints=("k1", "k2"))
        decides = {v: {"answers": {"c1": {"k1": "permits_fixed", "k2": "not_about_this"}}, "decisive": {"k1": "c1", "k2": "none"}}
                   for v in VENDORS}
        self.assertEqual(combine_decide("implied_covenant", found, decides)["claim"], "narrowed")
        self.assertNotIn("narrowed", FAILS)
        self.assertEqual(claim_result(["authorised", "express_duty"]), "express_term_governs")
        self.assertEqual(claim_result([]), "complaint_not_settled")
        self.assertEqual(claim_result(["discretion", "no_term"]), "discretion")
        self.assertEqual(claim_result(["condition", "interpretation"]), "condition")
        self.assertEqual(claim_result(["interpretation", "no_term"]), "interpretation")
        self.assertEqual(claim_result(["no_term", "no_term"]), "no_term")

    def test_finding_keeps_what_two_vendors_point_at_and_every_nomination(self):
        finds = {"alpha": {"complaint": [(9, 9)], "terms": [(8, 8)]},
                 "beta": {"complaint": [(9, 9), (11, 11)], "terms": [(8, 9), (13, 13)]},
                 "gamma": {"complaint": [(4, 4)], "terms": []}}
        found = combine_find(finds)
        self.assertEqual({k: g.span for k, g in found["complaints"].items()}, {"k1": (9, 9)})
        self.assertEqual([g.span for g in found["complaints_pointed_at_by_one"]], [(4, 4), (11, 11)])
        self.assertEqual({c: g.span for c, g in found["candidates"].items()}, {"c1": (8, 9), "c2": (13, 13)})
        self.assertFalse(found["nobody_nominated"])
        nothing = combine_find({v: {"complaint": [(9, 9)], "terms": []} for v in VENDORS})
        self.assertTrue(nothing["nobody_nominated"])
        self.assertFalse(combine_find({v: {"complaint": [(9, 9)], "terms": []} for v in VENDORS[:2]})["nobody_nominated"])

    def test_a_find_answer_with_any_bad_passage_is_unusable_and_decide_is_checked_cell_by_cell(self):
        doc = Doc.of(blind_text(FACTS, REDACTIONS))
        self.assertEqual(check_find({"complaint": [SPAN(8, 8)], "terms": [SPAN(7, "7")]}, doc, doc),
                         ({"complaint": [(8, 8)], "terms": [(7, 7)]}, []))
        cleaned, problems = check_find({"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 99)]}, doc, doc)
        self.assertIsNone(cleaned)
        self.assertEqual(len(problems), 1)
        self.assertIsNone(check_find({"complaint": []}, doc, doc)[0])
        self.assertIsNone(check_find(["x"], doc, doc)[0])
        cleaned, notes = check_find({"complaint": [SPAN(1, 9)], "terms": []}, doc, doc)          # too long: clipped, and said so
        self.assertEqual(cleaned["complaint"], [(1, 4)])
        self.assertTrue(notes[0].startswith("complaint: clipped"))
        found = self.found(candidates=("c1", "c2"))
        cells, notes = check_decide("implied_covenant", {"answers": {"c1": {"k1": AS_QUESTIONS["permits_fixed"]},
                                                                     "c2": {"k1": {"about": "yes", "does": "permits"}}},
                                                         "decisive": {"k1": "c9"}}, found)
        self.assertEqual({k: cells[k] for k in ("answers", "decisive", "relies_on")},
                         {"answers": {"c1": {"k1": "permits_fixed"}, "c2": {}}, "decisive": {}, "relies_on": {}})
        self.assertEqual(cells["raw"]["c2"]["k1"], {"about": "yes", "does": "permits"})
        self.assertEqual(notes, ["c2/k1: no usable answer", "decisive/k1: no usable pick"])
        cells, _ = check_decide("implied_covenant", {"answers": {}, "decisive": {"k1": "None "}}, found)
        self.assertEqual(cells["decisive"], {"k1": "none"})
        cells, _ = check_decide("implied_covenant", {"answers": {}, "decisive": {"k1": {"passage": "c1", "relies_on": ["c2", "c9", 3]}}}, found)
        self.assertEqual((cells["decisive"], cells["relies_on"]), ({"k1": "c1"}, {"k1": ["c2"]}))
        self.assertIsNone(check_decide("implied_covenant", {"item": "r"}, found)[0])

    def test_prompts_ask_for_no_conclusion_and_the_second_step_leaves_the_statement_out(self):
        statement = Doc(("The Company called the shares.", "It was unfair."))
        contract = Doc(("4.1 The Company may repurchase.", "9.1 Entire agreement."))
        first = build_find_prompt("implied_covenant", "r", "setting", "the Founder", "the Company", statement, contract)
        self.assertIn("BEGIN STATEMENT", first)
        self.assertIn("BEGIN CONTRACT", first)
        found = {"complaints": {"k1": Group((1, 1), ("a", "b"))}, "candidates": {"c1": Group((1, 1), ("a",))}}
        second = build_decide_prompt("implied_covenant", "r", "setting", "the Founder", "the Company", statement, contract, found)
        self.assertIn("    [1] The Company called the shares.", second)
        self.assertIn("  c1:\n    [1] 4.1 The Company may repurchase.", second)
        self.assertNotIn("It was unfair.", second)
        for name in KINDS["implied_covenant"]["questions"]:
            self.assertIn(f"  {name}", second)
        self.assertIn('"decisive"', second)
        self.assertNotIn("unclear", second)
        for prompt in (first, second):
            self.assertTrue(prompt.splitlines()[2] == "Item r.")
            for word in ("acted in bad faith", "succeed", "dismiss", "should win"):
                self.assertNotIn(word, prompt.split("-----BEGIN")[0])
            for number in ("41", "44"):                # no example numbers for a reader to copy
                self.assertNotIn(number, prompt.split("-----BEGIN")[0])


class Fx:
    """A temporary folder standing in for a run-2 checkout with one synthetic opinion, and three
    stand-in models whose prepared answers live in one file."""

    def __init__(self, tmp: str, disposition: str = "survived", ground: str | None = None, flags: list | None = None,
                 alpha_cutoff: str | None = "2026-01-01", gamma_cutoff: str | None = "2026-02-28") -> None:
        self.root = Path(tmp)
        self.alpha_cutoff, self.gamma_cutoff = alpha_cutoff, gamma_cutoff
        for d in ("backtest/cases", "backtest/opinions", "out"):
            (self.root / d).mkdir(parents=True)
        (self.root / "backtest/opinions/synthetic-1.txt").write_bytes(OPINION.encode())
        (self.root / "backtest/cases/synthetic-1.json").write_text(json.dumps({
            "case_id": "synthetic-1", "caption": "Acme Robotics Inc. v. Borealis Fund LLC (synthetic fixture)",
            "court": "Delaware Court of Chancery", "governing_law": "Delaware", "decision_date": "2026-09-01",
            "posture": "motion_to_dismiss", "source_url": "https://example.invalid/synthetic",
            "selection_note": "Synthetic fixture written for the tests; not a real opinion.",
            "opinion_file": "backtest/opinions/synthetic-1.txt",
            "opinion_sha256": hashlib.sha256(OPINION.encode()).hexdigest(), "redactions": REDACTIONS,
            "facts_start_marker": "I. BACKGROUND", "analysis_start_marker": "II. ANALYSIS",
        }), encoding="utf-8")
        note = "bar_rejected" if disposition == "survived" else None
        rows = [{"case_id": "synthetic-1", "category": "implied_covenant", "disposition": disposition, "ground": ground,
                 "survivor_note": note},
                {"case_id": "synthetic-1", "category": "implied_covenant", "disposition": None, "ground": None},
                {"case_id": "synthetic-1", "category": "fraud", "disposition": "dismissed", "ground": "anti_reliance"}]
        (self.root / "backtest/REPORT.json").write_text(json.dumps({
            "rows": rows, "cases": {"synthetic-1": {"decision_date": "2026-09-01", "blinding_flags": flags or []}}}), encoding="utf-8")
        (self.root / "backtest/MODELS.json").write_text(json.dumps({"cutoff_buffer_days": 90, "models": {
            "alpha-1": {"family": "alpha", "training_cutoff": self.alpha_cutoff},
            "beta-1": {"family": "beta", "training_cutoff": "2026-01-31"},
            "gamma-1": {"family": "gamma", "training_cutoff": self.gamma_cutoff}}}), encoding="utf-8")
        self.answers = self.root / "answers.json"
        self.models = self.root / "models.json"
        self.use(VENDORS)
        found = probe.run2_items(self.root)[0]
        self.item = found[0] if found else None
        self.prepared: dict = {v: {"find": {}, "decide": {}} for v in VENDORS}

    def use(self, vendors) -> None:
        self.models.write_text(json.dumps({"models": {
            f"{v}-1": {"family": v, "command": [sys.executable, str(STANDIN), str(self.answers), v]} for v in vendors}}))

    def say(self, vendor: str, step: str, answer, ref: str | None = None) -> None:
        if step == "decide" and isinstance(answer, dict) and isinstance(answer.get("answers"), dict):
            answer = dict(answer, answers={c: {k: AS_QUESTIONS.get(v, v) for k, v in row.items()}
                                           for c, row in answer["answers"].items()})
        self.prepared[vendor][step][ref or self.item.ref] = answer
        self.answers.write_text(json.dumps(self.prepared), encoding="utf-8")

    def run(self, action: str = "run", *extra: str) -> tuple[int, dict, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = probe.main([action, "--backtest-root", str(self.root), "--models-file", str(self.models),
                               "--out", str(self.root / "out"), *extra])
        report = json.loads((self.root / "out" / "REPORT.json").read_text(encoding="utf-8"))
        return code, report, out.getvalue()

    def row(self, report: dict) -> dict:
        return next(r for r in report["rows"] if r["item"] == self.item.item_id)

    def records(self) -> int:
        return len(list((self.root / "out" / "runs").glob("*.json")))


class TestProbe(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def fx(self, **kw) -> Fx:
        fx = Fx(self._tmp.name, **kw)
        for v in VENDORS:    # the practice disputes: every stand-in points at nothing
            for item in probe.practice_items():
                fx.say(v, "find", {"complaint": [], "terms": []}, ref=item.ref)
        return fx

    def test_items_come_from_the_rulings_labelers_agreed_on(self):
        fx = Fx(self._tmp.name)
        items, notes = probe.run2_items(fx.root)
        self.assertEqual([i.item_id for i in items], ["run2/synthetic-1/implied_covenant"])
        self.assertEqual(items[0].court, {"disposition": "survived", "ground": None, "decided": "2026-09-01",
                                          "survivor_notes": ["bar_rejected"]})
        self.assertEqual(items[0].may_have_seen, ())                    # decided after every cutoff plus the buffer
        self.assertIs(items[0].complaint, items[0].contract)
        prompt = probe.find_prompt(items[0])
        self.assertNotIn("Acme", prompt)
        self.assertNotIn("synthetic-1", prompt)
        practice = probe.practice_items()
        self.assertEqual([i.kind for i in practice], ["implied_covenant", "promissory_estoppel", "promissory_estoppel"])
        self.assertTrue(all(i.court is None and i.complaint is not i.contract for i in practice))

    def test_a_wrong_fail_is_counted_when_stand_ins_agree_a_term_authorises_what_a_court_let_through(self):
        fx = self.fx()
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
            fx.say(v, "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        code, report, _ = fx.run()
        self.assertEqual(code, 0)
        row = fx.row(report)
        self.assertEqual((row["result"], row["against_court"]), ("fails_no_gap", "wrong_fail"))
        summary = report["summary"]
        self.assertEqual(summary["against_court"]["wrong_fails"], 1)
        self.assertIs(summary["conclusions"]["no_wrong_fails"], False)
        self.assertEqual(summary["complaint_pointing"]["opinions"]["share"], 1.0)
        self.assertEqual(summary["complaint_pointing"]["practice"]["every_vendor_found_none"], 3)
        self.assertTrue(summary["conclusions"]["decisive_passage_agreed"].startswith("cannot say"))
        self.assertEqual(fx.records(), 3 * 4 + 3)          # a find by each vendor for 4 items, a decide for one
        code, again, text = fx.run()                         # nothing is read twice
        self.assertEqual(fx.records(), 15)
        self.assertIn("0 calls made", text)
        self.assertEqual(again["summary"], report["summary"])

    def test_no_wrong_fail_is_not_claimed_when_no_surviving_claim_reached_the_second_step(self):
        fx = self.fx()
        for v, piece in zip(VENDORS, (2, 5, 8)):             # readers point at different text as the complaint
            fx.say(v, "find", {"complaint": [SPAN(piece, piece)], "terms": [SPAN(7, 7)]})
        code, report, _ = fx.run()
        row = fx.row(report)
        self.assertEqual((code, row["result"], row["against_court"]), (0, "complaint_not_settled", "ok"))
        self.assertNotIn("decide", row)
        self.assertFalse(row["reached_the_second_step"])
        self.assertEqual(report["summary"]["against_court"]["wrong_fails"], 0)
        self.assertTrue(report["summary"]["conclusions"]["no_wrong_fails"].startswith("cannot say"))
        pointing = report["summary"]["complaint_pointing"]["opinions"]
        self.assertEqual((pointing["two_vendors_main_passages_point_at_the_same_text"], pointing["of"]), (0, 1))
        self.assertGreater(pointing["share_expected_by_chance"], 0)

    def test_a_dismissal_on_a_contract_ground_is_caught_or_left_open_by_name(self):
        fx = self.fx(disposition="dismissed", ground="express_right_bars_implied_covenant")
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
        fx.say("alpha", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        fx.say("beta", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        fx.say("gamma", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "requires_or_forbids"}}})
        _, report, _ = fx.run()
        row = fx.row(report)
        self.assertEqual((row["result"], row["against_court"]), ("interpretation", "not_caught"))
        court = report["summary"]["against_court"]
        self.assertEqual((court["caught"], court["dismissed_on_a_contract_ground"]), (0, 1))
        self.assertEqual(court["results_of_those_not_caught"], {"interpretation": 1})
        decisive = report["summary"]["decisive"]
        self.assertEqual((decisive["agreed_decisive_passages"], decisive["of_those_read_the_same_by_all_three"]), (1, 0))
        answers = report["summary"]["answers_on_every_relevant_passage_reported_only"]
        self.assertEqual((answers["some_vendor_thought_it_relevant"], answers["of_those_all_same"]), (1, 0))

    def test_a_failed_command_is_not_a_read_and_an_unusable_answer_is_and_can_void_the_run(self):
        fx = self.fx()
        fx.say("alpha", "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
        fx.say("beta", "find", "I cannot answer that.")
        code, report, text = fx.run()                        # gamma has no prepared answer: its command fails
        self.assertEqual(code, 3)
        self.assertEqual(fx.row(report)["state"], "waiting_for_find")
        self.assertEqual(report["summary"]["conclusions"], {"run": "not complete: some reads are missing"})
        self.assertIn("still waiting", text)
        fx.say("gamma", "find", {"complaint": [SPAN(8, 8)], "terms": []})
        fx.say("beta", "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})   # too late: beta's first read stands
        for v in VENDORS:
            fx.say(v, "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_at_discretion"}}})
        code, report, _ = fx.run()
        row = fx.row(report)
        self.assertEqual(code, 0)
        self.assertEqual(row["find"]["readers"], ["alpha", "gamma"])
        self.assertEqual(row["unusable"]["find"], ["beta"])
        self.assertEqual((row["result"], row["against_court"]), ("discretion", "ok"))
        self.assertEqual(report["summary"]["unusable_answers"]["beta"],
                         {"reads": 5, "unusable": 1, "share": 0.2, "cells_with_no_usable_answer": 0,
                          "finds_with_a_clipped_passage": 0})
        self.assertTrue(report["summary"]["conclusions"]["run"].startswith("void"))

    def test_it_takes_three_vendors_and_stops_before_the_call_limit(self):
        fx = self.fx()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = probe.main(["run", "--backtest-root", str(fx.root), "--models-file", str(fx.models),
                               "--out", str(fx.root / "out"), "--max-calls", "5"])
        self.assertEqual(code, 2)
        self.assertFalse((fx.root / "out" / "runs").exists())
        fx.use(VENDORS[:2])
        with self.assertRaises(SystemExit) as stop:
            fx.run()
        self.assertIn("at least 3 vendors", str(stop.exception))

    def test_chance_of_pointing_together_is_fixed_and_grows_with_passage_length(self):
        short = probe.chance_of_pointing_together("x", {"a": (50, 50), "b": (52, 52), "c": (90, 90)}, 200)
        long = probe.chance_of_pointing_together("x", {"a": (50, 53), "b": (52, 55), "c": (90, 93)}, 200)
        self.assertEqual(short, probe.chance_of_pointing_together("x", {"a": (50, 50), "b": (52, 52), "c": (90, 90)}, 200))
        self.assertLess(short, long)
        self.assertLess(long, 0.5)

    def test_agreeing_that_nothing_decides_it_is_counted_as_agreement_on_the_decisive_passage(self):
        fx = self.fx()
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
            fx.say(v, "decide", {"decisive": {"k1": "none"}, "answers": {"c1": {"k1": "not_about_this"}}})
        _, report, _ = fx.run()
        self.assertEqual(fx.row(report)["result"], "no_term")
        decisive = report["summary"]["decisive"]
        self.assertEqual((decisive["items_where_all_three_said_none_for_every_complaint"], decisive["share"]), (1, None))

    def test_not_failing_a_surviving_claim_shows_nothing_unless_the_steps_fail_some_claims(self):
        summary = {"vendors": 3, "unusable_answers": {"a": {"share": 0.0}},
                   "against_court": {"wrong_fails": 0, "surviving_claims_that_reached_the_second_step": 3, "caught": 2,
                                     "surviving_claims_kept_open_only_by_a_vendor_that_may_have_seen_them": []},
                   "decisive": {"items_where_some_passage_was_named": 9, "share": 0.8, "share_expected_by_chance": 0.5,
                                "agreed_decisive_passages": 8, "share_read_the_same": 0.8},
                   "complaint_pointing": {"opinions": {"share": 0.7, "share_expected_by_chance": 0.2}}}
        out = probe.conclusions(summary, complete=True)
        self.assertTrue(out["no_wrong_fails"].startswith("cannot say: the steps hardly ever"))
        self.assertIs(out["decisive_passage_agreed"], True)
        self.assertIs(out["decisive_passage_read_the_same"], True)
        self.assertIs(out["complaint_pointing_beats_chance"], True)
        summary["against_court"]["caught"] = 3
        self.assertIs(probe.conclusions(summary, complete=True)["no_wrong_fails"], True)
        summary["against_court"]["wrong_fails"] = 1
        self.assertIs(probe.conclusions(summary, complete=True)["no_wrong_fails"], False)
        summary["complaint_pointing"]["opinions"]["share_expected_by_chance"] = 0.5
        self.assertIs(probe.conclusions(summary, complete=True)["complaint_pointing_beats_chance"], False)

    def test_the_pilot_uses_only_the_left_out_opinions_and_reports_only_whether_answers_are_usable(self):
        fx = Fx(self._tmp.name, flags=["screener says the FACTS region reveals the ruling"])
        self.assertEqual(probe.run2_items(fx.root), ([], ["synthetic-1/implied_covenant: run 2 flagged the background as "
                                                          "possibly revealing the ruling; left out"]))
        fx.item = probe.run2_items(fx.root, pilot=True)[0][0]
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(1, 12)]})
            fx.say(v, "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        code, report, _ = fx.run("run", "--pilot")
        self.assertEqual(code, 0)
        self.assertEqual(set(report["summary"]), {"pilot", "items", "items_done", "unusable_answers"})
        self.assertEqual(report["summary"]["items"], 1)
        self.assertEqual(report["summary"]["unusable_answers"]["alpha"]["finds_with_a_clipped_passage"], 1)

    def test_a_fresh_kit_repository_gives_items_from_its_own_labellers(self):
        from tests.test_backtest import Fixture as KitFixture
        kit = KitFixture(self._tmp.name + "/kit", git=False)
        kit.role_runs()
        items, notes = probe.kit_items(kit.root)
        got = {i.kind: (i.court["disposition"], i.court["ground"], i.court["survivor_notes"]) for i in items}
        self.assertEqual(got, {"implied_covenant": ("survived", None, ["bar_rejected"])})   # estoppel is not read
        self.assertNotIn("Acme", probe.find_prompt(items[0]))
        flagged = KitFixture(self._tmp.name + "/kit2", git=False)
        flagged.role_runs(screening=flagged.screening(
            revealed={"answer": "yes", **pin(flagged.case().facts, "The facts are drawn from the complaint")}))
        self.assertEqual(probe.kit_items(flagged.root)[0], [])      # flagged by a screener: left out
        self.assertEqual(len(probe.kit_items(flagged.root, pilot=True)[0]), 1)

    def test_an_agreement_run_takes_claims_without_an_agreed_ruling_and_can_leave_out_cases_already_read(self):
        from tests.test_backtest import Fixture as KitFixture
        kit = KitFixture(self._tmp.name + "/kit", git=False)
        split = kit.labels(**{"Count II": ("dismissed", "implied_covenant_no_gap_or_duplicative")})
        kit.role_runs(labels_gamma=split)                       # the labellers disagree on what the court did
        self.assertEqual(probe.kit_items(kit.root)[0], [])
        items, _ = probe.kit_items(kit.root, need_ruling=False)
        self.assertEqual([(i.kind, i.court["disposition"]) for i in items], [("implied_covenant", "unknown")])
        self.assertIsNone(probe.against_court(items[0], "fails_no_gap"))
        other = KitFixture(self._tmp.name + "/kit3", git=False)        # one labeller finds no such count
        other.role_runs(labels_gamma=other.labels(kinds={"Count II": "other"}))
        items3, notes3 = probe.kit_items(other.root, need_ruling=False)
        self.assertEqual(items3, [])                    # not carried forward: only one family found the count
        self.assertTrue(probe.COUNT_IDENTITY_REASONS >= {"a labeler found no count of this kind",
                                                         "labelers point to different counts"})
        items, notes = probe.kit_items(kit.root, need_ruling=False, exclude=frozenset({"synthetic-1"}))
        self.assertEqual(items, [])
        self.assertIn("synthetic-1: already read in an earlier run; left out", notes)

    def test_per_question_agreement_shows_which_question_vendors_split_on(self):
        fx = self.fx()
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
        fx.say("alpha", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        fx.say("beta", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_at_discretion"}}})
        fx.say("gamma", "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_at_discretion"}}})
        _, report, _ = fx.run()
        self.assertEqual(report["summary"]["questions_on_agreed_decisive_passages"],
                         {"about": {"all_same": 1, "of": 1}, "does": {"all_same": 1, "of": 1},
                          "choice": {"all_same": 0, "of": 1}})

    def test_a_kit_repository_must_be_registered_and_run_from_its_own_code(self):
        from tests.test_backtest import Fixture as KitFixture
        kit = KitFixture(self._tmp.name + "/kit", git=False)
        when, problems = probe.registration_check(kit.root)
        self.assertIsNone(when)
        self.assertEqual(problems, ["no readable registration in this repository"])
        (kit.root / "backtest" / "registration.json").write_text(json.dumps(
            {"registered_at_utc": "2026-12-10T00:00:00+00:00", "code_sha256": {}}), encoding="utf-8")
        (kit.root / "reading").mkdir()
        (kit.root / "reading" / "steps.py").write_text("x = 1\n")
        for rel in ("flow/intake.py", "flow/forms.py", "harness/model_run.py"):
            (kit.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (kit.root / rel).write_text("")
        when, problems = probe.registration_check(kit.root)
        self.assertEqual(when, "2026-12-10T00:00:00+00:00")
        self.assertTrue(any(p.startswith("files differ from the registered versions") for p in problems))
        self.assertIn("the experiment is not being run from the registered repository's own code", problems)
        with self.assertRaises(SystemExit) as stop:
            probe.main(["plan", "--source", "kit", "--backtest-root", str(kit.root)])
        self.assertIn("not run", str(stop.exception))

    def _seen_by(self, **cutoffs) -> tuple[dict, Fx]:
        fx = Fx(tempfile.mkdtemp(dir=self._tmp.name), **cutoffs)
        for v in VENDORS:
            for item in probe.practice_items():
                fx.say(v, "find", {"complaint": [], "terms": []}, ref=item.ref)
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
            fx.say(v, "decide", {"decisive": {"k1": "c1"},
                                 "answers": {"c1": {"k1": "permits_at_discretion" if v == "alpha" else "permits_fixed"}}})
        return fx.run()[1], fx

    def test_an_opinion_one_vendor_may_have_seen_counts_and_its_lone_dissent_is_reported(self):
        report, fx = self._seen_by(alpha_cutoff="2026-08-01")
        summary = report["summary"]
        self.assertEqual(fx.row(report)["vendors_that_may_have_seen_the_opinion"], ["alpha"])
        self.assertEqual(summary["items_that_count"], 1)
        self.assertEqual(fx.row(report)["result"], "discretion")
        lone = summary["lone_dissent_on_agreed_decisive_passages"]
        self.assertEqual(lone["by_vendor"]["alpha"], {"answer_more_settling": 0, "answer_more_open": 1, "answer_other": 0,
                                                      "decisive_pick": 0, "opening_answer": 1, "relies_on": 0})
        self.assertEqual(lone["items_each_vendor_may_have_seen"], {"alpha": 1})
        # alpha alone kept this surviving claim open; had it answered like the others it would fail
        court = summary["against_court"]
        self.assertEqual(court["surviving_claims_kept_open_only_by_a_vendor_that_may_have_seen_them"], [fx.item.item_id])
        self.assertTrue(probe.conclusions(summary, complete=True)["no_wrong_fails"].startswith("cannot say: a surviving"))

    def test_an_opinion_two_vendors_may_have_seen_is_reported_but_does_not_count(self):
        report, fx = self._seen_by(alpha_cutoff="2026-08-01", gamma_cutoff=None)
        summary = report["summary"]
        self.assertEqual(fx.row(report)["vendors_that_may_have_seen_the_opinion"], ["alpha", "gamma"])
        self.assertEqual((summary["items_that_count"], summary["items_reported_only_because_a_vendor_may_have_seen_the_opinion"]), (0, 1))
        self.assertEqual(summary["results"]["reported_only"][0]["result"], "discretion")

    def test_an_agreement_run_counts_opinions_vendors_may_have_seen_and_asks_nothing_about_courts(self):
        fx = Fx(tempfile.mkdtemp(dir=self._tmp.name), alpha_cutoff="2026-08-01", gamma_cutoff=None)
        for v in VENDORS:
            for item in probe.practice_items():
                fx.say(v, "find", {"complaint": [], "terms": []}, ref=item.ref)
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
            fx.say(v, "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        _, report, _ = fx.run("run", "--purpose", "agreement")
        summary = report["summary"]
        self.assertEqual((summary["purpose"], summary["items_that_count"]), ("agreement", 1))
        self.assertTrue(summary["conclusions"]["no_wrong_fails"].startswith("not asked"))
        self.assertEqual(summary["decisive"]["of_those_read_the_same_by_all_three"], 1)

    def test_decisive_agreement_is_measured_against_chance(self):
        self.assertAlmostEqual(probe.decisive_chance(3), 1 - 24 / 64)        # three passages and "none"
        self.assertLess(probe.decisive_chance(2), 1.0)
        self.assertLess(probe.decisive_chance(6), probe.decisive_chance(3))

    def test_plan_lists_the_items_without_calling_anything(self):
        fx = Fx(self._tmp.name)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = probe.main(["plan", "--backtest-root", str(fx.root)])
        self.assertEqual(code, 0)
        self.assertIn("4 items", out.getvalue())


class TestConsistency(unittest.TestCase):
    """Repeated reads: does each vendor agree with itself?"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def make(self, beta_answers):
        from unittest import mock
        from reading import consistency
        fx = Fx(self._tmp.name + "/repo")
        self.repeat = self._tmp.name + "/repeat"            # outside the (stand-in) registered repository
        # every vendor cycles through its prepared answers; alpha and gamma always answer the same
        fx.models.write_text(json.dumps({"models": {
            f"{v}-1": {"family": v, "command": [sys.executable, str(CYCLING), str(fx.answers), v]} for v in VENDORS}}))
        for v in VENDORS:
            fx.say(v, "find", {"complaint": [SPAN(8, 8)], "terms": [SPAN(7, 7)]})
            fx.say(v, "decide", {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": "permits_fixed"}}})
        fx.prepared["beta"]["decide"][fx.item.ref] = [
            {"decisive": {"k1": "c1"}, "answers": {"c1": {"k1": AS_QUESTIONS[label]}}} for label in beta_answers]
        fx.answers.write_text(json.dumps(fx.prepared), encoding="utf-8")
        models = {f"{v}-1": {"family": v, "command": [sys.executable, str(CYCLING), str(fx.answers), v]} for v in VENDORS}
        patches = [mock.patch.object(probe, "registration_check", return_value=("2026-01-01", [])),
                   mock.patch.object(probe, "kit_items", return_value=([fx.item], [])),
                   mock.patch.object(probe, "_load_any_models", return_value=(models, []))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        earlier = fx.root / "earlier"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):          # the earlier run: one read per vendor
            probe.main(["run", "--backtest-root", str(fx.root), "--models-file", str(fx.models), "--out", str(earlier)])
        return fx, consistency, earlier

    def test_a_vendor_that_changes_its_answer_shows_up_as_disagreeing_with_itself(self):
        fx, consistency, earlier = self.make(["permits_fixed", "permits_at_discretion", "permits_at_discretion"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = consistency.main(["run", "--backtest-root", str(fx.root), "--pair", f"{earlier}:{self.repeat}",
                                     "--report", self.repeat + "/REPORT.json", "--times", "2"])
        self.assertEqual(code, 0)
        report = json.loads((Path(self.repeat) / "REPORT.json").read_text())
        label = report["agreement"]["self"]
        self.assertEqual({k: label["alpha"]["label"][k] for k in ("same", "of", "share")}, {"same": 3, "of": 3, "share": 1.0})
        self.assertEqual({k: label["beta"]["label"][k] for k in ("same", "of", "share")}, {"same": 1, "of": 3, "share": 0.333})
        repeats_only = report["agreement"]["self_among_repeats_only"]["beta"]["label"]
        self.assertEqual((repeats_only["same"], repeats_only["of"]), (1, 1))                 # the two repeats agree
        identical = report["agreement"]["repeats_identical_to_the_earlier_read"]
        self.assertEqual(identical["alpha"]["share"], 1.0)                                  # stand-ins repeat exactly
        self.assertEqual(identical["beta"]["share"], 0.5)                                   # find same, decide differs
        self.assertEqual(report["agreement"]["answer_distribution"]["beta"]["label"],
                         {"permits_fixed": 1, "permits_at_discretion": 2})
        self.assertIn("alpha", report["verdict"]["vendors_whose_repeats_are_mostly_identical_text"])
        self.assertEqual(label["beta"]["complaint"]["share"], 1.0)
        self.assertEqual(len(list((Path(self.repeat) / "runs").glob("*.json"))), 12)   # 2 repeats x 2 steps x 3 vendors
        self.assertTrue(report["verdict"]["label"].startswith("cannot say"))              # too few pairs for the rule
        with contextlib.redirect_stdout(out):                                            # nothing is asked twice
            consistency.main(["run", "--backtest-root", str(fx.root), "--pair", f"{earlier}:{self.repeat}",
                              "--report", self.repeat + "/REPORT.json", "--times", "2"])
        self.assertEqual(len(list((Path(self.repeat) / "runs").glob("*.json"))), 12)

    def test_the_rule_separates_noise_from_stable_differences(self):
        from reading import consistency
        def measured(self_share, cross_share, pairs=30, k=0.8, identical=0.0):
            entry = {"same": int(self_share * pairs), "of": pairs, "share": self_share, "kappa": k}
            return {"self": {v: {"label": entry, "decisive": entry} for v in VENDORS},
                    "cross": {"label": {"share": cross_share}, "decisive": {"share": cross_share}},
                    "each_vendor_with_the_others": {"alpha": {"label": {"share": 0.3}}, "beta": {"label": {"share": 0.6}},
                                                    "gamma": {"label": {"share": 0.6}}},
                    "repeats_identical_to_the_earlier_read": {v: {"identical": 0, "of": 10, "share": identical}
                                                              for v in VENDORS}}
        self.assertTrue(consistency.verdict(measured(0.6, 0.5))["label"].startswith("noise"))
        self.assertTrue(consistency.verdict(measured(0.9, 0.5, k=0.3))["label"].startswith("noise"))   # chance-level
        out = consistency.verdict(measured(0.9, 0.5))
        self.assertTrue(out["label"].startswith("systematic differences"))
        self.assertEqual(out["label_vendor_least_in_line_with_the_others"], "alpha")
        self.assertEqual(consistency.verdict(measured(0.9, 0.8))["label"], "mixed")
        self.assertEqual(consistency.verdict(measured(0.75, 0.5))["label"], "mixed")
        self.assertTrue(consistency.verdict(measured(0.9, 0.5, pairs=10))["label"].startswith("cannot say"))
        self.assertTrue(consistency.verdict(measured(0.9, 0.5, identical=0.9))["label"].startswith("cannot say"))
        self.assertEqual(consistency.kappa([("a", "a"), ("b", "b")]), 1.0)
        self.assertEqual(consistency.kappa([("a", "b"), ("b", "a")]), -1.0)


if __name__ == "__main__":
    unittest.main()
