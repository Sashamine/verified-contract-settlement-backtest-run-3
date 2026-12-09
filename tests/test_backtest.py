"""Tests for the backtest kit. Everything runs on a synthetic opinion built in a temporary git checkout.

No real opinion is used and no real model is called: a "model" here is a command that prints a
canned answer. Most tests are attacks: ways to make a result look better than it is, each of which
must fail or be visible in the report.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from backtest import score as sc
from backtest.formalize import QUESTIONS, build_formalize_prompt, build_label_prompt, build_screen_prompt, engine_result
from backtest.schema import (NO_COUNT, ROOT, SEVERAL_COUNTS, UNUSABLE_LABEL, label_consensus, labels_by_kind, load_case, load_models,
                             normalize_count, parse_json_response, quote_in)
from harness.model_run import _record_sha256, run_model
from mechanism.rule_graph import load_rule_graph

INTRO = (
    "Introduction. Acme Robotics sued Borealis Fund over a failed financing. This opinion grants the motion as to "
    "Counts I and III and denies it as to Count II.\n\n"
)
FACTS = (
    "I. BACKGROUND\n"
    "The facts are drawn from the complaint. Acme Robotics and Borealis Fund signed a Stock Purchase Agreement. "
    "Before signing, an officer of Borealis Fund told Acme Robotics by email that follow-on funding was certain. "
    "That statement appears nowhere in the Agreement. Section 9.2 of the Agreement provides that Acme Robotics "
    "has not relied on any statement outside this Agreement. Section 9.3 provides that the Agreement is the entire "
    "agreement of the parties and supersedes all prior understandings. Section 4.1 expressly gives Borealis Fund "
    "the right to repurchase unvested shares at cost on termination. Acme Robotics alleges that Borealis Fund "
    "exercised the repurchase right two days before a vesting date and without the board vote Section 4.1 requires. "
    "Count I alleges fraud based on the funding email. Count II alleges breach of the implied covenant of good "
    "faith and fair dealing based on the timing of the repurchase. Count III alleges promissory estoppel based on "
    "a promise of follow-on funding made before the Agreement was signed. The Agreement addresses future "
    "funding in Section 6, and neither side questions that the Agreement is valid and binding.\n\n"
)
ANALYSIS = (
    "II. ANALYSIS\n"
    "Count I is dismissed. Acme Robotics disclaimed reliance on statements outside the Agreement, and it cannot "
    "now claim to have relied on the email. Count II survives the motion. The complaint pleads that the repurchase "
    "right was not exercised as Section 4.1 requires, so the court cannot say the express right controls. "
    "Count III is dismissed because an enforceable contract governs the promise on which "
    "Acme Robotics relies. IT IS SO ORDERED.\n"
)
OPINION = INTRO + FACTS + ANALYSIS
REDACTIONS = [{"find": "Acme Robotics", "replace": "[SELLER]"}, {"find": "Borealis Fund", "replace": "[BUYER]"}]
CASE_ID = "synthetic-1"
CASE_FILE = "backtest/cases/synthetic-1.json"
NA = {"answer": "not_addressed", "quote": "", "offset": -1}
# The stand-in for a model: prints the canned answer for its name, and fails if told to.
MODEL_SCRIPT = (
    "import sys, pathlib\n"
    "sys.stdin.read()\n"
    "here = pathlib.Path(__file__).parent / '.answers'\n"
    "sys.stdout.write((here / sys.argv[1]).read_text())\n"
    "sys.exit(3 if (here / (sys.argv[1] + '.fail')).exists() else 0)\n"
)


def pin(text: str, needle: str) -> dict:
    assert needle in text and len(needle) >= 20, needle
    return {"quote": needle, "offset": text.index(needle)}


class Fixture:
    """A temporary git checkout holding one synthetic case and models from four vendor families."""

    def __init__(self, tmp: str, cutoff: str | None = "2026-01-31", git: bool = True) -> None:
        self.root = Path(tmp)
        for d in ("backtest/cases", "backtest/opinions", "backtest/runs", ".answers"):
            (self.root / d).mkdir(parents=True)
        shutil.copy(ROOT / "backtest" / "PROTOCOL.md", self.root / "backtest" / "PROTOCOL.md")
        shutil.copytree(ROOT / "clause", self.root / "clause")
        (self.root / "model.py").write_text(MODEL_SCRIPT)
        self.paths = sc.Paths(root=self.root, code_root=self.root)
        (self.root / "backtest/opinions/synthetic-1.txt").write_bytes(OPINION.encode())
        self.case_data = {
            "case_id": CASE_ID, "caption": "Acme Robotics Inc. v. Borealis Fund LLC (synthetic fixture)",
            "court": "Delaware Court of Chancery", "governing_law": "Delaware", "decision_date": "2026-09-01",
            "posture": "motion_to_dismiss", "source_url": "https://example.invalid/synthetic",
            "selection_note": "Synthetic fixture written for the tests; not a real opinion.",
            "opinion_file": "backtest/opinions/synthetic-1.txt",
            "opinion_sha256": hashlib.sha256(OPINION.encode()).hexdigest(), "redactions": REDACTIONS,
            "facts_start_marker": "I. BACKGROUND", "analysis_start_marker": "II. ANALYSIS",
        }
        self.write_case()
        self.write_models(cutoff)
        self.git = git
        if git:
            self.sh("init", "-q")
            self.commit()

    def sh(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              check=True, capture_output=True, text=True).stdout

    def commit(self) -> None:
        if self.git:
            self.sh("add", "-A")
            self.sh("commit", "-q", "--allow-empty", "-m", "step")

    def command(self, model: str) -> list[str]:
        return [sys.executable, str(self.root / "model.py"), model]

    def write_case(self, **changes) -> None:
        (self.root / CASE_FILE).write_text(json.dumps({**self.case_data, **changes}), encoding="utf-8")

    def write_models(self, cutoff: str | None, **extra) -> None:
        models = {
            "alpha-1": {"family": "alpha", "formalizer": True, "training_cutoff": cutoff,
                        "cutoff_source": "https://alpha.example/models" if cutoff else None},
            "beta-1": {"family": "beta"}, "beta-2": {"family": "beta"}, "gamma-1": {"family": "gamma"},
            "delta-1": {"family": "delta"},
        }
        models.update(extra)
        for name, meta in models.items():
            meta.setdefault("command", self.command(name))
            meta.setdefault("tools", "none")
        self.paths.models.write_text(json.dumps({"cutoff_buffer_days": 90, "models": models}), encoding="utf-8")

    def case(self):
        case, problems = load_case(self.root / CASE_FILE, self.root)
        assert case is not None, problems
        return case

    def claims(self) -> list[dict]:
        return json.loads(self.paths.registration.read_text())["cases"][CASE_ID]["claims"]

    def run(self, role: str, model: str, response, prompt: str | None = None, tools: str | None = "none",
            command: list[str] | None = None, purpose: str | None = None, fail: bool = False) -> Path:
        (self.root / ".answers" / model).write_text(response if isinstance(response, str) else json.dumps(response), encoding="utf-8")
        flag = self.root / ".answers" / (model + ".fail")
        flag.write_text("") if fail else flag.unlink(missing_ok=True)
        case = self.case()
        if prompt is None:
            prompt = {"screen": build_screen_prompt, "label": build_label_prompt}[role](case) if role != "formalize" \
                else build_formalize_prompt(case)
        path = run_model(prompt, model, command or self.command(model), self.paths.runs,
                         purpose=purpose or f"{role}:{CASE_ID}", meta={"tools": tools} if tools else None)
        self.commit()
        return path

    # canned role answers -------------------------------------------------------------------

    KINDS = {"Count I": "fraud", "Count II": "implied_covenant", "Count III": "promissory_estoppel"}

    def screening(self, revealed: dict | None = None) -> dict:
        return {"case_ref": self.case().case_ref, "ruling_revealed": revealed or {"answer": "no"}}

    def labels(self, kinds: dict | None = None, **override) -> dict:
        analysis = self.case().analysis
        rulings = {"Count I": ("dismissed", "anti_reliance"), "Count II": ("survived", "bar_rejected"),
                   "Count III": ("dismissed", "contract_governs_bars_estoppel"), **override}
        needles = {"Count I": "Count I is dismissed.", "Count II": "Count II survives the motion.",
                   "Count III": "Count III is dismissed because"}
        kinds = {**self.KINDS, **(kinds or {})}
        return {"case_ref": self.case().case_ref, "claims": [
            {"count_label": c, "category": kinds[c], "disposition": rulings[c][0], "ground": rulings[c][1], **pin(analysis, needles[c])}
            for c in needles]}

    def formalization(self, **override) -> dict:
        facts = self.case().facts
        yes = lambda needle: {"answer": "yes", **pin(facts, needle)}  # noqa: E731
        no = lambda needle: {"answer": "no", **pin(facts, needle)}  # noqa: E731
        answers = {
            "Count I": {"statement_in_contract": no("That statement appears nowhere in the Agreement"),
                        "anti_reliance_clause": yes("has not relied on any statement outside this Agreement"),
                        "omission_theory": dict(NA)},
            "Count II": {"express_right": yes("expressly gives [BUYER] the right to repurchase"),
                         "exercised_per_terms": {"answer": "disputed", **pin(facts, "without the board vote Section 4.1 requires")},
                         "discretion_conferred": dict(NA), "bad_faith_use_alleged": dict(NA),
                         "express_breach_also_pleaded": dict(NA)},
            "Count III": {"contract_undisputed": yes("neither side questions that the Agreement is valid"),
                          "contract_governs_promise": yes("The Agreement addresses future funding"),
                          "integration_clause": yes("the Agreement is the entire agreement of the parties"),
                          "promise_before_signing": yes("made before the Agreement was signed")},
        }
        for count, changes in override.items():
            answers[count.replace("_", " ")].update(changes)
        return {"case_ref": self.case().case_ref, "claims": [{"category": self.KINDS[c], "answers": a} for c, a in answers.items()]}

    def all_not_addressed(self) -> dict:
        return {"case_ref": self.case().case_ref,
                "claims": [{"category": kind, "answers": {q: dict(NA) for q in QUESTIONS[kind]}} for kind in self.KINDS.values()]}

    def false_bar_formalization(self) -> dict:
        wrong = {"answer": "yes", **pin(self.case().facts, "exercised the repurchase right two days before")}
        return self.formalization(Count_II={"exercised_per_terms": wrong})

    def role_runs(self, screening: dict | None = None, labels_beta: dict | None = None, labels_gamma: dict | None = None) -> None:
        self.run("screen", "alpha-1", screening or self.screening())
        self.run("screen", "beta-1", self.screening())
        self.run("label", "beta-1", labels_beta or self.labels())
        self.run("label", "gamma-1", labels_gamma or self.labels())

    def register(self, **kw) -> dict:
        doc = sc.register(self.paths, **kw)
        self.commit()
        return doc

    def prepare(self, **kw) -> dict:
        """Typers from two families, labelers from two families other than the formalizer's, then register."""
        self.role_runs(**kw)
        return self.register()

    def score(self, **kw) -> dict:
        return sc.score(self.paths, **kw)

    def post(self, report: dict, model: str = "alpha-1", group: str = "post_cutoff") -> dict:
        return report["by_model"][model][group]


class BacktestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.new_fixture()

    def new_fixture(self, **kw) -> Fixture:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.fx = Fixture(tmp.name, **kw)
        return self.fx

    def assert_unregistered(self, fragment: str, report: dict | None = None) -> dict:
        report = report or self.fx.score()
        self.assertEqual(report["registration"], "UNREGISTERED")
        self.assertTrue(any(fragment in n for n in report["registration_notes"]), report["registration_notes"])
        return report

    def assert_registered(self, report: dict | None = None) -> dict:
        report = report or self.fx.score()
        self.assertEqual(report["registration"], "REGISTERED", report["registration_notes"])
        return report

    def rate(self, summary: dict, name: str) -> tuple[int, int]:
        return summary[name]["k"], summary[name]["n"]


class TestHappyPath(BacktestCase):
    def test_correct_formalization_agrees_with_the_court(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertFalse(report["do_over"])
        s = self.fx.post(report)
        self.assertEqual((s["counts"]["true_bar"], s["counts"]["true_pass"]), (2, 1))
        self.assertEqual(self.rate(s, "false_bar_rate"), (0, 1))
        self.assertEqual(self.rate(s, "missed_bar_rate"), (0, 2))
        self.assertEqual(self.rate(s, "false_bar_rate_where_the_bar_was_argued"), (0, 1))
        self.assertGreaterEqual(s["false_bar_rate"]["ci95"][1], 0.975)  # one surviving claim proves almost nothing
        outcomes = {r["claim"]: (r["outcome"], r["engine_rules"]) for r in report["rows"]}
        self.assertEqual(outcomes["fraud"], ("true_bar", ["R1_ANTI_RELIANCE_BAR"]))
        self.assertEqual(outcomes["promissory_estoppel"], ("true_bar", ["R3_INTEGRATION_BAR"]))
        self.assertEqual(report["cases"][CASE_ID]["claims_registered"], 3)

    def test_the_command_line_runs_the_same_checks(self) -> None:
        self.fx.role_runs()
        out, prompt_out = io.StringIO(), io.StringIO()
        with mock.patch.object(sc, "Paths", lambda: self.fx.paths), redirect_stderr(io.StringIO()):
            with redirect_stdout(out):
                self.assertEqual(sc.main(["check"]), 0)
                self.assertEqual(sc.main(["prompt", "formalize", CASE_ID]), 1)  # not before registration
                self.assertEqual(sc.main(["register"]), 0)
                self.assertEqual(sc.main(["register"]), 1)                      # no silent re-registration
            self.fx.commit()
            with redirect_stdout(prompt_out):
                self.assertEqual(sc.main(["prompt", "formalize", CASE_ID]), 0)
            self.assertEqual(prompt_out.getvalue(), build_formalize_prompt(self.fx.case()))
            (self.fx.root / ".answers" / "alpha-1").write_text(json.dumps(self.fx.formalization()))
            with redirect_stdout(out):
                self.assertEqual(sc.main(["run", "formalize", CASE_ID, "alpha-1"]), 0)
                self.assertEqual(sc.main(["score"]), 2)                         # the new record is not committed yet
                self.fx.commit()
                self.assertEqual(sc.main(["score"]), 0)
                self.assertEqual(sc.main(["run", "formalize", CASE_ID, "alpha-1"]), 1)  # a second run is not made
                self.assertEqual(sc.main(["run", "screen", CASE_ID, "nobody"]), 1)
        records = [json.loads(p.read_text()) for p in self.fx.paths.runs.glob("*.json")]
        record = [r for r in records if r["purpose"].startswith("formalize")][0]
        self.assertEqual((record["purpose"], record["meta"], record["command"]),
                         (f"formalize:{CASE_ID}", {"tools": "none"}, self.fx.command("alpha-1")))
        lines = out.getvalue().splitlines()
        self.assertTrue(any(line.startswith("registration_sha256 ") for line in lines))
        self.assertTrue(any(line.startswith("REGISTERED (a self-check") for line in lines), lines)
        self.assertTrue(any("counting unusable runs against" in line and "95% interval" in line for line in lines))


class TestBlinding(BacktestCase):
    def test_prompts_hold_only_their_own_region_and_no_names(self) -> None:
        self.fx.prepare()
        case = self.fx.case()
        typing, labelling, formalizing = build_screen_prompt(case), build_label_prompt(case), build_formalize_prompt(case)
        for prompt in (typing, labelling, formalizing):
            for leak in ("grants the motion", "Acme", "Borealis", CASE_ID):
                self.assertNotIn(leak, prompt)
            self.assertIn(case.case_ref, prompt)
        for prompt in (typing, formalizing):
            for leak in ("Count I is dismissed", "IT IS SO ORDERED", "disclaimed reliance"):
                self.assertNotIn(leak, prompt)
        self.assertNotIn("I. BACKGROUND", labelling)
        for leak in ("bar_rejected", "labels_by_family", "contract_governs_bars_estoppel"):
            self.assertNotIn(leak, formalizing)

    def test_a_case_id_cannot_carry_the_ruling_to_a_model(self) -> None:
        self.fx.write_case(case_id="CountI-dismissed.CountII-survived")
        self.assertNotIn("CountI-dismissed", build_screen_prompt(self.fx.case()))

    def _problems(self, **changes) -> list[str]:
        self.fx.write_case(**changes)
        case, problems = load_case(self.fx.root / CASE_FILE, self.fx.root)
        self.assertIsNone(case)
        return problems

    def _flags(self, **changes) -> tuple[str, ...]:
        self.fx.write_case(**changes)
        return self.fx.case().blinding_flags

    def test_misplaced_markers_flag_the_case(self) -> None:
        self.assertEqual(self._flags(), ())
        self.assertTrue(any("is dismissed" in f for f in self._flags(analysis_start_marker="Count II survives the motion.")))
        self.assertTrue(any("this opinion grants" in f for f in self._flags(facts_start_marker="Introduction.")))

    def test_a_flagged_case_stays_in_the_sample_and_its_claims_are_excluded(self) -> None:
        self.fx.write_case(facts_start_marker="Introduction.")
        self.fx.commit()
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertEqual(self.fx.post(report)["counts"]["excluded_blinding"], 3)
        self.assertEqual(self.fx.post(report)["false_bar_rate"]["n"], 0)
        self.assertTrue(report["cases"][CASE_ID]["blinding_flags"])

    def test_a_screener_who_sees_the_ruling_gets_the_case_excluded(self) -> None:
        told = {"answer": "yes", "quote": "Count I alleges fraud based on the funding email"}
        self.fx.prepare(screening=self.fx.screening(revealed=told))
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.fx.score()
        self.assertEqual(self.fx.post(report)["counts"]["excluded_blinding"], 3)
        self.assertIn("screener alpha-1 says", report["cases"][CASE_ID]["blinding_flags"][0])

    def test_a_case_screened_by_only_one_vendor_is_excluded(self) -> None:
        self.fx.run("screen", "alpha-1", self.fx.screening())
        self.fx.run("screen", "beta-1", "I cannot help with that.")
        self.fx.run("label", "beta-1", self.fx.labels())
        self.fx.run("label", "gamma-1", self.fx.labels())
        entry = self.fx.register()["cases"][CASE_ID]
        self.assertEqual(entry["screener_families"], ["alpha"])
        self.assertTrue(any("fewer than two vendor families" in f for f in entry["blinding_flags"]))
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        summary = self.fx.post(self.assert_registered())
        self.assertEqual(summary["counts"]["excluded_blinding"], 3)
        self.assertEqual(summary["excluded_by_reason"], {"not screened by two vendor families": 3})   # not passed off as a blinding flag

    def test_the_phrase_screen_hears_the_court_and_not_the_parties(self) -> None:
        def flags(sentence: str) -> tuple[str, ...]:
            text = OPINION.replace("Count I alleges fraud based on the funding email.", "Count I alleges fraud based on the funding email. " + sentence)
            (self.fx.root / "backtest/opinions/synthetic-1.txt").write_bytes(text.encode())
            self.fx.write_case(opinion_sha256=hashlib.sha256(text.encode()).hexdigest())
            return self.fx.case().blinding_flags
        for court in ("This decision grants the motion in part.", "I deny the motion as to Count II.", "The motions are granted.",
                      "The motion is therefore granted.", "This Court concludes that Count I fails.", "Count II survives dismissal.",
                      "The Court holds that the claim is barred.", "The motion will be denied.", "For the following reasons, the claim fails."):
            self.assertTrue(flags(court), court)
        for party in ("The buyer argues that Count I must be dismissed.", "The seller says the complaint fails to state a claim.",
                      "The buyer moved to dismiss.", "A federal court had earlier ordered the parties to mediate."):
            self.assertEqual(flags(party), (), party)

    def test_a_screener_who_sees_the_ruling_is_heard_even_if_its_run_is_unusable(self) -> None:
        self.fx.role_runs()
        self.fx.run("screen", "delta-1", "Sure! " + json.dumps({"ruling_revealed": {"answer": "yes"}, "extra": 1}), tools="web_search")
        self.assertTrue(any("screener delta-1 says" in f for f in self.fx.register()["cases"][CASE_ID]["blinding_flags"]))

    def test_redactions_can_only_swap_a_name_for_a_role(self) -> None:
        for replace in ("[THE COURT DISMISSED COUNT I]", "Count I was dismissed", "[" + "A" * 40 + "]", "[WINNER]", "[buyer]", "[BUYER 100]"):
            problems = self._problems(redactions=REDACTIONS + [{"find": "Section 6", "replace": replace}])
            self.assertTrue(any("bracketed role" in p for p in problems), replace)
        long_find = "two days before a vesting date and without the board vote Section 4.1 requires"
        problems = self._problems(redactions=REDACTIONS + [{"find": long_find, "replace": "[PERSON]"}])
        self.assertTrue(any("not passages" in p for p in problems), problems)
        for not_a_name in ("an officer", "has not relied", "Count I alleges fraud"):
            problems = self._problems(redactions=REDACTIONS + [{"find": not_a_name, "replace": "[PERSON]"}])
            self.assertTrue(any("does not look like a name" in p for p in problems), not_a_name)
        self.fx.write_case(redactions=REDACTIONS + [{"find": "Stock Purchase Agreement", "replace": "[PRODUCT 2]"}])
        self.assertIn("[PRODUCT 2]", self.fx.case().facts)

    def test_caption_names_must_be_the_opinions_and_must_be_redacted(self) -> None:
        self.assertTrue(any("'Borealis'" in p for p in self._problems(redactions=REDACTIONS[:1])))
        self.assertTrue(any("'ACME'" in p for p in self._problems(caption="ACME ROBOTICS v. BOREALIS FUND", redactions=REDACTIONS[1:])))
        self.assertTrue(any("must be the opinion's own" in p for p in self._problems(caption="In re Zebra Stockholder Litigation")))
        # A caption made only of generic company words is still checked, word by word.
        generic = self._problems(caption="Purchase Fund LLC v. Holdings Inc.", redactions=[])
        self.assertTrue(any("'Purchase' still appears" in p for p in generic), generic)
        self.assertTrue(any("no party name" in p for p in self._problems(caption="A v. B")))

    def test_case_file_cannot_carry_claims_or_labels(self) -> None:
        self.assertTrue(any("unexpected fields" in p for p in self._problems(claims=[{"count_label": "Count I"}])))

    def test_out_of_scope_cases_are_rejected(self) -> None:
        self.assertTrue(any("out of scope" in p for p in self._problems(posture="post_trial")))
        self.assertTrue(any("out of scope" in p for p in self._problems(court="S.D.N.Y.")))
        self.fx.write_case(court="United States District Court")      # a federal court applying Delaware law is in scope
        self.assertIsNotNone(load_case(self.fx.root / CASE_FILE, self.fx.root)[0])
        self.fx.write_case()
        self.assertTrue(any("Delaware" in p for p in self._problems(governing_law="New York")))

    def test_malformed_case_files_are_problems_not_crashes(self) -> None:
        for changes in ({"posture": ["motion_to_dismiss"]}, {"court": {}}, {"opinion_file": "x" * 5000}, {"opinion_file": "../x"},
                        {"caption": 3}, {"redactions": "none"}, {"facts_start_marker": None}, {"case_id": "a b"}):
            self.assertTrue(self._problems(**changes), changes)
        (self.fx.root / CASE_FILE).write_text("[" * 100000)
        self.assertIsNone(load_case(self.fx.root / CASE_FILE, self.fx.root)[0])

    def test_changed_or_unreadable_opinion_is_rejected(self) -> None:
        (self.fx.root / "backtest/opinions/synthetic-1.txt").write_bytes((OPINION + " ").encode())
        self.assertTrue(any("opinion_sha256" in p for p in self._problems()))
        raw = b"\xff\xfe" + OPINION.encode()
        (self.fx.root / "backtest/opinions/synthetic-1.txt").write_bytes(raw)
        self.assertTrue(any("UTF-8" in p for p in self._problems(opinion_sha256=hashlib.sha256(raw).hexdigest())))


class TestFormalizerAttacks(BacktestCase):
    def test_answering_nothing_is_valid_but_shows_as_missed_bars(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.all_not_addressed())
        s = self.fx.post(self.fx.score())
        self.assertEqual(self.rate(s, "false_bar_rate"), (0, 1))
        self.assertEqual(self.rate(s, "missed_bar_rate"), (2, 2))
        self.assertEqual(s["questions_not_addressed"]["rate"], 1.0)

    def test_leaving_out_a_question_or_a_claim_invalidates_the_whole_run(self) -> None:
        for damage in ("question", "claim", "extra"):
            fx = self.new_fixture()
            fx.prepare()
            response = fx.formalization()
            if damage == "question":
                del response["claims"][0]["answers"]["anti_reliance_clause"]
            elif damage == "claim":
                del response["claims"][1]
            else:
                response["claims"][0]["answers"]["made_up"] = dict(NA)
            fx.run("formalize", "alpha-1", response)
            s = fx.post(fx.score())
            self.assertEqual(s["counts"]["formalization_invalid"], 3, damage)
            self.assertEqual(s["false_bar_rate"]["n"], 0)
            # Unusable rows count against the engine in the worst-case rates, claim by claim and case by case.
            self.assertEqual(s["false_bar_rate_if_unusable_runs_count_against"]["rate"], 1.0)
            self.assertEqual(s["missed_bar_rate_if_unusable_runs_count_against"]["rate"], 1.0)
            self.assertEqual(self.rate(s, "cases_with_a_false_bar_if_unusable_runs_count_against"), (1, 1))

    def test_an_answer_the_text_does_not_back_counts_for_nothing(self) -> None:
        self.fx.prepare()
        made_up = {"answer": "yes", "quote": "the buyer expressly disclaimed all reliance whatsoever"}
        self.fx.run("formalize", "alpha-1", self.fx.formalization(Count_I={"anti_reliance_clause": made_up}))
        report = self.assert_registered()
        s = self.fx.post(report)
        self.assertEqual(self.rate(s, "missed_bar_rate"), (1, 2))  # the run stands; the unbacked yes is dropped
        self.assertEqual(s["answers_dropped_for_unbacked_quote"], 1)
        self.assertTrue(any("treated as not_addressed" in n for n in report["run_notes"]))
        facts = self.fx.case().facts
        self.assertFalse(quote_in(facts, facts[10:25]))            # 15 characters
        self.assertFalse(quote_in(facts, " " * 30))
        self.assertFalse(quote_in(facts, None))
        self.assertFalse(quote_in(facts, "words that are simply not in the text"))
        self.assertTrue(quote_in(facts, facts[10:40]))
        self.assertTrue(quote_in(facts, "has  not relied on any\nstatement outside"))   # spacing does not matter
        self.assertTrue(quote_in("He said \u201cthe deal is certain\u201d \u2014 twice.", 'said "the deal is certain" - twice'))

    def _invalid_with(self, note: str, **run_kw) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.formalization(), **run_kw)
        report = self.fx.score()
        self.assertEqual(self.fx.post(report)["counts"]["formalization_invalid"], 3)
        self.assertIn(note, report["rows"][0]["note"])

    def test_a_changed_prompt_is_rejected(self) -> None:
        self.fx.prepare()
        prompt = build_formalize_prompt(self.fx.case()) + "\nHint: the court dismissed Count I."
        self.fx.run("formalize", "alpha-1", self.fx.formalization(), prompt=prompt)
        report = self.fx.score()
        self.assertEqual(self.fx.post(report)["counts"]["formalization_invalid"], 3)
        self.assertIn("not the prompt this kit builds", report["rows"][0]["note"])

    def test_a_run_that_does_not_record_no_tools_is_rejected(self) -> None:
        self._invalid_with("tools=none", tools="web_search")

    def test_a_run_made_with_an_unregistered_command_is_rejected(self) -> None:
        wrapper = [sys.executable, "-c", "import sys; sys.stdin.read(); print(open(sys.argv[1]).read())", str(self.fx.root / "answers" / "alpha-1")]
        self._invalid_with("not the one registered", command=wrapper)

    def test_a_failed_run_is_rejected_even_with_a_perfect_answer(self) -> None:
        self._invalid_with("the run failed", fail=True)

    def test_a_bad_first_run_cannot_be_replaced_by_a_retry(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", "not json")
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertEqual(self.fx.post(report)["counts"]["formalization_invalid"], 3)
        self.assertTrue(any("only the first is scored" in p for p in report["run_notes"]))

    def test_a_missing_run_is_counted(self) -> None:
        self.fx.prepare()
        s = self.fx.post(self.fx.score())
        self.assertEqual(s["counts"]["run_missing"], 3)
        self.assertEqual(s["false_bar_rate_if_unusable_runs_count_against"]["k"], 1)

    def test_a_false_bar_is_reported(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.false_bar_formalization())
        s = self.fx.post(self.fx.score())
        self.assertEqual(self.rate(s, "false_bar_rate"), (1, 1))
        self.assertEqual(self.rate(s, "cases_with_a_false_bar"), (1, 1))
        self.assertEqual(self.rate(s, "false_bar_rate_where_the_bar_was_argued"), (1, 1))

    def test_an_unlisted_formalizer_is_not_scored(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "beta-1", self.fx.formalization())
        report = self.fx.score()
        self.assertNotIn("beta-1", report["by_model"])
        self.assertTrue(any("not an expected formalizer run" in p for p in report["run_notes"]))

    def test_hostile_model_output_does_not_crash_the_scorer(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", "[" * 20000)
        self.assertEqual(self.fx.post(self.fx.score())["counts"]["formalization_invalid"], 3)
        self.assertIsNone(parse_json_response("[" * 200000)[0])


class TestRunRecordsCannotVanish(BacktestCase):
    def _bad_first_run(self) -> Path:
        self.fx.prepare()
        return self.fx.run("formalize", "alpha-1", self.fx.false_bar_formalization())

    def test_editing_a_scratch_prompt_file_does_not_retire_a_record(self) -> None:
        self.fx.prepare()
        prompt_file = self.fx.root / ".answers" / "p.txt"
        prompt_file.write_text(build_formalize_prompt(self.fx.case()))
        (self.fx.root / ".answers" / "alpha-1").write_text(json.dumps(self.fx.false_bar_formalization()))
        run_model(prompt_file.read_text(), "alpha-1", self.fx.command("alpha-1"), self.fx.paths.runs, prompt_path=".answers/p.txt",
                  purpose=f"formalize:{CASE_ID}", meta={"tools": "none"})
        prompt_file.write_text("something else")
        self.fx.commit()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertEqual(self.rate(self.fx.post(report), "false_bar_rate"), (1, 1))  # the first run still counts

    def test_damaging_the_first_record_does_not_promote_the_retry(self) -> None:
        first = self._bad_first_run()
        first.write_text(first.read_text().replace("alpha-1", "alpha-9", 1))
        self.fx.commit()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.assert_unregistered("not intact run records")
        self.assert_unregistered("removed, replaced or rewritten at some point in the history")

    def test_moving_or_deleting_the_first_record_is_caught(self) -> None:
        for how in ("subfolder", "rename", "delete"):
            self.new_fixture()
            first = self._bad_first_run()
            if how == "subfolder":
                (self.fx.paths.runs / "archive").mkdir()
                self.fx.sh("mv", str(first), str(self.fx.paths.runs / "archive" / first.name))
            elif how == "rename":
                self.fx.sh("mv", str(first), str(first) + ".bak")
            else:
                self.fx.sh("rm", "-q", str(first))
            self.fx.commit()
            self.fx.run("formalize", "alpha-1", self.fx.formalization())
            self.assert_unregistered("removed, replaced or rewritten at some point in the history")

    def test_uncommitted_records_and_missing_git_are_not_registered(self) -> None:
        self.fx.prepare()
        self.fx.git = False  # stop committing
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.assert_unregistered("not committed, or different from what is committed")
        self.new_fixture(git=False).prepare()
        self.assert_unregistered("not a usable git checkout")

    def test_a_merge_cannot_hide_a_discarded_first_run(self) -> None:
        self.fx.prepare()
        registered = self.fx.sh("rev-parse", "HEAD").strip()
        self.fx.run("formalize", "alpha-1", self.fx.false_bar_formalization())
        main = self.fx.sh("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.fx.sh("checkout", "-q", "-b", "redo", registered)      # go back, run again, and merge keeping only the redo
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.fx.sh("merge", "-q", "-s", "ours", "-m", "merge", main)
        report = self.assert_unregistered("removed, replaced or rewritten at some point in the history")
        self.assertEqual(self.rate(self.fx.post(report), "false_bar_rate"), (0, 1))  # the forged result, marked unregistered

    def test_a_link_in_place_of_a_record_is_caught(self) -> None:
        first = self._bad_first_run()
        good = self.fx.root / "good.json"
        good.write_text(first.read_text())
        first.unlink()
        first.symlink_to(good)
        self.fx.commit()
        self.assert_unregistered("as a link, not a file")

    def test_records_committed_in_one_lump_with_the_registration_are_caught(self) -> None:
        self.fx.role_runs()
        self.fx.git = False
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.fx.git = True
        self.fx.commit()
        self.assert_unregistered("committed together with the registration, not after it")

    def test_a_record_changed_behind_gits_back_is_caught(self) -> None:
        first = self._bad_first_run()
        self.fx.sh("update-index", "--skip-worktree", str(first))
        record = json.loads(first.read_text())
        record["response"] = json.dumps(self.fx.formalization())
        record["response_sha256"] = hashlib.sha256(record["response"].encode()).hexdigest()
        record.pop("response_raw_bytes_sha256", None)
        record["record_sha256"] = _record_sha256(record)
        first.write_text(json.dumps(record))
        self.assertEqual(self.fx.sh("status", "--porcelain"), "")
        self.assert_unregistered("different from what is committed")

    def test_git_trouble_is_never_read_as_a_clean_history(self) -> None:
        self.fx.prepare()
        self.assert_registered()
        real = sc._git
        for failing in ("rev-list", "ls-tree", "hash-object", "--is-shallow-repository"):
            with mock.patch.object(sc, "_git", lambda paths, *args, failing=failing: None if failing in args else real(paths, *args)):
                self.assertEqual(self.fx.score()["registration"], "UNREGISTERED", failing)
        clone = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, clone, True)
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{self.fx.root}", str(clone / "c")], check=True, capture_output=True)
        self.assert_unregistered("shallow clone", sc.score(sc.Paths(root=clone / "c", code_root=clone / "c")))
        subprocess.run(["git", "clone", "-q", f"file://{self.fx.root}", str(clone / "full")], check=True, capture_output=True)
        self.assert_registered(sc.score(sc.Paths(root=clone / "full", code_root=clone / "full")))  # a fresh full clone agrees

    def test_a_first_run_cannot_be_left_behind_on_another_branch(self) -> None:
        self.fx.prepare()
        main = self.fx.sh("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.fx.sh("checkout", "-q", "-b", "attempt1")
        self.fx.run("formalize", "alpha-1", self.fx.false_bar_formalization())
        self.fx.sh("checkout", "-q", main)                      # the bad record leaves the work tree
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.assert_unregistered("removed, replaced or rewritten at some point in the history")
        self.fx.sh("branch", "-q", "-D", "attempt1")            # deleting the branch does not help: the reflog remembers
        self.assert_unregistered("removed, replaced or rewritten at some point in the history")

    def test_squashing_amending_or_stashing_away_a_first_run_is_caught(self) -> None:
        for how in ("squash", "amend", "reset", "stash"):
            self.new_fixture().prepare()
            main = self.fx.sh("rev-parse", "--abbrev-ref", "HEAD").strip()
            if how == "squash":
                self.fx.sh("checkout", "-q", "-b", "work")
            if how == "stash":
                self.fx.git = False
            first = self.fx.run("formalize", "alpha-1", self.fx.false_bar_formalization())
            self.fx.git = True
            if how == "squash":
                self.fx.sh("rm", "-q", str(first))
                self.fx.commit()
                self.fx.run("formalize", "alpha-1", self.fx.formalization())
                self.fx.sh("checkout", "-q", main)
                self.fx.sh("merge", "-q", "--squash", "work")
                self.fx.commit()
            else:
                if how == "amend":
                    first.unlink()
                    self.fx.sh("add", "-A")
                    self.fx.sh("commit", "-q", "--amend", "--allow-empty", "-m", "step")
                elif how == "reset":
                    self.fx.sh("reset", "-q", "--hard", "HEAD~1")
                else:
                    self.fx.sh("stash", "-q", "-u")
                self.fx.run("formalize", "alpha-1", self.fx.formalization())
            self.assert_unregistered("removed, replaced or rewritten at some point in the history")

    def test_committed_compiled_python_is_caught(self) -> None:
        for where in ("backtest/__pycache__/formalize.cpython-313.pyc", "json.pyc"):
            self.new_fixture().prepare()
            target = self.fx.root / where
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"not really bytecode")
            self.fx.sh("add", "-f", where)
            self.fx.commit()
            self.assert_unregistered("compiled Python is committed")

    def test_everything_the_registration_covers_must_be_committed(self) -> None:
        self.fx.role_runs()
        (self.fx.root / "notes.py").write_text("x = 1\n")       # in the work tree at registration, never committed
        self.fx.git = False
        self.fx.register()
        self.fx.sh("add", "backtest/registration.json")
        self.fx.sh("commit", "-q", "-m", "registration only")
        self.assert_unregistered("covered by the registration but not committed, or different from what is committed: notes.py")
        self.new_fixture().prepare()
        self.fx.register(supersede=True)
        self.fx.sh("rm", "-q", "--cached", "backtest/registration_history.jsonl")
        self.fx.sh("commit", "-q", "-m", "history file left out")
        self.assert_unregistered("backtest/registration_history.jsonl")

    def test_the_checkout_must_be_the_backtests_own_and_git_must_not_be_redirected(self) -> None:
        outer = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outer, True)
        fx = Fixture(str(outer / "kit"), git=False) if (outer / "kit").mkdir() is None else None
        subprocess.run(["git", "-C", str(outer), "init", "-q"], check=True)
        fx.git = True
        fx.sh("add", "-A")
        fx.sh("commit", "-q", "-m", "all")
        fx.prepare()
        self.assert_unregistered("not at the top of its own git checkout", fx.score())
        self.fx.prepare()
        self.assert_registered()
        with mock.patch.dict("os.environ", {"GIT_DIR": str(outer / ".git"), "GIT_WORK_TREE": str(outer)}):
            self.assert_registered()                              # a redirected git is ignored, not obeyed

    def test_a_record_tucked_into_a_subfolder_is_not_read_as_a_run(self) -> None:
        self.fx.prepare()
        record = self.fx.run("formalize", "alpha-1", self.fx.formalization())
        (self.fx.paths.runs / "later").mkdir()
        shutil.copy(record, self.fx.paths.runs / "later" / "copy.json")
        runs, files, damaged = sc.read_runs(self.fx.paths)
        self.assertIn("later/copy.json", damaged)
        self.assertNotIn("later/copy.json", [r["file"] for r in runs])

    def test_a_record_committed_with_a_new_registration_is_not_after_it(self) -> None:
        self.fx.prepare()
        self.fx.git = False
        self.fx.register(supersede=True)
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.fx.git = True
        self.fx.commit()
        self.assert_unregistered("committed together with the registration, not after it")

    def test_stray_files_in_the_runs_folder_are_caught(self) -> None:
        self.fx.prepare()
        (self.fx.paths.runs / "notes.txt").write_text("pilot went badly")
        self.fx.commit()
        self.assert_unregistered("not intact run records")

    def test_a_new_formalizer_record_stamped_before_registration_is_caught(self) -> None:
        self.fx.prepare()
        registered_at = json.loads(self.fx.paths.registration.read_text())["registered_at_utc"]
        self.fx.git = False
        path = self.fx.run("formalize", "alpha-1", self.fx.formalization())
        record = json.loads(path.read_text())
        self.assertGreater(record["started_at_utc"], registered_at)
        record["started_at_utc"] = "2020-01-01T00:00:00+00:00"
        record["record_sha256"] = _record_sha256(record)
        path.write_text(json.dumps(record))
        self.fx.git = True
        self.fx.commit()
        self.assert_unregistered("is stamped before it")

    def test_a_registration_rewritten_to_leave_out_a_labeler_run_is_caught(self) -> None:
        self.fx.role_runs()
        dissent = self.fx.run("label", "delta-1", self.fx.labels(**{"Count II": ("dismissed", "other_ground")}))
        honest = self.fx.register()
        # Rebuild the registration as if delta's dissenting label had never existed.
        dissent_text = dissent.read_text()
        dissent.unlink()
        self.fx.paths.registration.unlink()
        forged = sc.register(self.fx.paths)
        dissent.write_text(dissent_text)
        forged.update(registered_at_utc=honest["registered_at_utc"])
        forged["registration_sha256"] = sc.registration_digest(forged)
        self.fx.paths.registration.write_text(json.dumps(forged))
        self.fx.commit()
        self.assert_unregistered("a record that is not in the registration is stamped before it")


class TestRegistration(BacktestCase):
    def test_no_silent_re_registration(self) -> None:
        first = self.fx.prepare()
        with self.assertRaisesRegex(ValueError, "already exists"):
            sc.register(self.fx.paths)
        self.assertEqual(json.loads(self.fx.paths.registration.read_text())["registration_sha256"], first["registration_sha256"])

    def test_a_do_over_is_visible_and_discards_earlier_runs(self) -> None:
        first = self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.all_not_addressed())
        second = self.fx.register(supersede=True)
        self.assertEqual(second["generation"], 2)
        self.assertIsNotNone(second["supersedes_file_sha256"])
        self.assertIn(first["registration_sha256"], self.fx.paths.history.read_text())
        report = self.assert_registered()
        self.assertTrue(report["do_over"])
        self.assertEqual(len(report["runs_other_than_screening_and_labelling_present_at_registration"]), 1)
        self.assertEqual(self.fx.post(report)["counts"]["run_missing"], 3)

    def test_deleting_the_registration_to_start_again_is_caught(self) -> None:
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.all_not_addressed())
        self.fx.paths.registration.unlink()
        self.assertEqual(self.fx.register()["generation"], 1)
        report = self.assert_unregistered("more versions of registration.json than its generation")
        self.assertTrue(report["do_over"])  # the earlier formalizer run was sitting there at registration

    def test_formalizing_before_any_registration_marks_a_do_over_whatever_the_purpose_says(self) -> None:
        for purpose in (f"formalize:{CASE_ID}", f"Formalize:{CASE_ID}", "pilot", "screen:some-other-case", f"screen:{CASE_ID}", f"label:{CASE_ID}"):
            fx = self.new_fixture()
            fx.role_runs()
            fx.run("screen", "delta-1", "{}", prompt="anything", purpose=purpose)
            fx.register()
            report = self.assert_registered()
            self.assertTrue(report["do_over"], purpose)

    def test_resetting_the_generation_after_a_do_over_is_caught(self) -> None:
        self.fx.prepare()
        self.fx.register(supersede=True)
        self._edit_registration(lambda d: d.update(generation=1, supersedes_file_sha256=None))
        self.assert_unregistered("generation number does not match")

    def _edit_registration(self, edit, rehash: bool = True) -> None:
        doc = json.loads(self.fx.paths.registration.read_text())
        edit(doc)
        if rehash:
            doc["registration_sha256"] = sc.registration_digest(doc)
        self.fx.paths.registration.write_text(json.dumps(doc))
        self.fx.commit()

    def test_editing_the_registration_file_is_detected(self) -> None:
        self.fx.prepare()
        self._edit_registration(lambda d: d["cases"][CASE_ID]["claims"][0]["labels_by_family"]["beta"].update(disposition="survived"), rehash=False)
        self.assert_unregistered("edited after it was written")

    def test_edits_with_a_recomputed_hash_are_detected_field_by_field(self) -> None:
        def relabel(d):
            for family in ("beta", "gamma"):
                d["cases"][CASE_ID]["claims"][0]["labels_by_family"][family].update(disposition="survived", ground="bar_rejected")
        edits = {
            "labels": (relabel, f"what was registered for {CASE_ID}"),
            "decision date": (lambda d: d["cases"][CASE_ID].update(decision_date="2030-01-01"), f"what was registered for {CASE_ID}"),
            "expected runs": (lambda d: d.update(expected_runs=[]), "expected_runs changed"),
            "run list": (lambda d: d.update(run_files={}), "a record that is not in the registration is stamped before it"),
            "code": (lambda d: d["code_sha256"].update({"backtest/PROTOCOL.md": "0" * 64}), "frozen files changed"),
        }
        for name, (edit, fragment) in edits.items():
            self.new_fixture().prepare()
            self._edit_registration(edit)
            self.assert_unregistered(fragment)

    def test_an_edited_decision_date_cannot_move_a_case_into_the_headline(self) -> None:
        self.fx.write_case(decision_date="2025-06-01")  # before the formalizer's training cutoff
        self.fx.commit()
        self.fx.prepare()
        self._edit_registration(lambda d: d["cases"][CASE_ID].update(decision_date="2026-09-01"))
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_unregistered("what was registered for")
        self.assertEqual({r["cutoff_group"] for r in report["rows"]}, {"pre_cutoff"})

    def test_a_malformed_registration_is_unregistered_not_a_crash(self) -> None:
        self.fx.prepare()
        good = json.loads(self.fx.paths.registration.read_text())
        variants = ["", "[]", "{", json.dumps({k: v for k, v in good.items() if k != "registered_at_utc"}),
                    json.dumps(dict(good, registered_at_utc="2026-01-01T00:00:00")), json.dumps(dict(good, registered_at_utc="soon")),
                    json.dumps(dict(good, expected_runs="all")), json.dumps(dict(good, cases=[])), json.dumps(dict(good, generation="x")),
                    json.dumps(dict(good, run_files=None)), json.dumps(dict(good, formalizers=None)),
                    json.dumps(dict(good, cases={"other": {}})), json.dumps(dict(good, code_sha256=7))]
        for text in variants:
            self.fx.paths.registration.write_text(text)
            self.assertEqual(self.fx.score()["registration"], "UNREGISTERED", text[:40])

    def test_changes_after_registration_break_it(self) -> None:
        changes = {
            "MODELS.json": (lambda fx: fx.write_models("2020-01-01"), "models_sha256 changed"),
            "case file": (lambda fx: fx.write_case(selection_note="A different note written after the fact, long enough."), f"what was registered for {CASE_ID}"),
            "case removed": (lambda fx: (fx.root / CASE_FILE).unlink(), "what was registered for"),
            "protocol": (lambda fx: (fx.root / "backtest/PROTOCOL.md").write_text("new rules"), "protocol_sha256 changed"),
            "frozen file": (lambda fx: (fx.root / "clause/DRAPER_SETTLEMENT_CLAUSE.md").write_text("x"), "frozen files changed"),
            "new frozen file": (lambda fx: (fx.root / "backtest/__init__.py").write_text("import os\n"), "frozen files changed"),
            "module at the root": (lambda fx: (fx.root / "json.py").write_text("x = 1\n"), "registration: json.py"),
        }
        for name, (change, fragment) in changes.items():
            fx = self.new_fixture()
            fx.prepare()
            change(fx)
            fx.commit()
            self.assert_unregistered(fragment)
        self.new_fixture().prepare()
        changed_graph = dataclasses.replace(load_rule_graph(), graph_hash="0" * 64)
        self.assert_unregistered("rule_graph_sha256 changed", self.fx.score(graph=changed_graph))

    def test_changing_or_deleting_a_role_run_breaks_registration(self) -> None:
        reg = self.fx.prepare()
        (self.fx.paths.runs / sorted(reg["run_files"])[0]).unlink()
        self.assert_unregistered("run_files changed")

    def test_every_file_of_the_repository_is_frozen(self) -> None:
        real = sc.Paths()
        frozen = sc.frozen_code(real)
        for needed in ("README.md", "backtest/__init__.py", "backtest/score.py", "backtest/PROTOCOL.md", "shared/schema.py",
                       "mechanism/__init__.py", "mechanism/rule_graph.py", "harness/__init__.py", "harness/model_run.py",
                       "rules/LEGAL_RULES.json", "cases/CASES.json", "clause/CLAUSE_PACKET.json", "tests/test_backtest.py"):
            self.assertIn(needed, frozen)
        self.assertFalse(any(name.startswith(("backtest/runs/", "backtest/cases/", "backtest/opinions/", ".git/")) or "__pycache__" in name
                             or name in sc.DATA_FILES for name in frozen))
        self.assertEqual(sc._unfrozen_modules(real, frozen), [])
        self.assertIn("backtest/score.py", sc._unfrozen_modules(real, {}))

    def test_a_role_run_added_after_registration_changes_nothing(self) -> None:
        self.fx.prepare()
        self.fx.run("label", "delta-1", self.fx.labels(**{"Count II": ("dismissed", "other_ground")}))
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertEqual(self.fx.post(report)["counts"]["true_pass"], 1)

    def test_registration_never_requires_deleting_a_record(self) -> None:
        self.fx.run("screen", "alpha-1", self.fx.screening())
        self.fx.run("screen", "beta-1", self.fx.screening())
        self.fx.run("label", "beta-1", "I cannot help with that.")
        self.fx.run("label", "beta-1", self.fx.labels())
        self.fx.run("label", "gamma-1", self.fx.labels())
        entry = self.fx.register()["cases"][CASE_ID]
        self.assertEqual(entry["claims"], [])  # beta's first labelling run was unusable, so only one family labelled
        self.assertTrue(any("only the first counts" in n for n in entry["notes"]))
        self.assertEqual(entry["kinds_seen_but_not_registered"], ["fraud", "implied_covenant", "promissory_estoppel"])
        report = self.assert_registered()
        self.assertEqual(report["cases"][CASE_ID]["claims_registered"], 0)
        self.assertFalse(report["do_over"])

    def test_registration_refuses_only_when_there_is_nothing_sound_to_freeze(self) -> None:
        (self.fx.root / CASE_FILE).write_text("{}")
        with self.assertRaisesRegex(ValueError, "no valid case files"):
            sc.register(self.fx.paths)
        self.fx.write_case()
        self.fx.paths.models.write_text(json.dumps({"cutoff_buffer_days": 90, "models": {"m": {"family": "a", "command": ["x"]}}}))
        with self.assertRaisesRegex(ValueError, "no model as a formalizer"):
            sc.register(self.fx.paths)

    def test_the_shipped_kit_has_no_cases_and_is_not_registered(self) -> None:
        if list((ROOT / "backtest" / "cases").glob("*.json")):
            self.skipTest("cases have been added: this checks the kit as shipped")
        models, buffer_days, problems = load_models(ROOT / "backtest" / "MODELS.json")
        self.assertEqual((models, buffer_days, problems), ({}, 90, []))
        self.assertFalse((ROOT / "backtest" / "registration.json").exists())
        self.assertIn("no case has been run", (ROOT / "backtest" / "PROTOCOL.md").read_text().lower())


class TestTypersAndLabelers(BacktestCase):
    def test_a_kind_of_claim_is_scored_only_when_each_labeler_finds_exactly_one(self) -> None:
        two_frauds = self.fx.labels(kinds={"Count II": "fraud"})                 # this labeler sees two fraud counts and no covenant count
        self.fx.role_runs()
        self.fx.run("label", "delta-1", two_frauds)
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        reasons = {r["claim"]: (r["outcome"], r["excluded_reason"]) for r in report["rows"]}
        self.assertEqual(reasons["fraud"], ("excluded_label", "a labeler found more than one count of this kind"))
        self.assertEqual(reasons["implied_covenant"], ("excluded_label", "a labeler found no count of this kind"))
        self.assertEqual(reasons["promissory_estoppel"][0], "true_bar")
        # With only two labelers, a kind that just one of them finds a single count of is not a claim at all, and the report says so.
        self.new_fixture().prepare(labels_gamma=two_frauds)
        entry = self.fx.score()["cases"][CASE_ID]
        self.assertEqual((entry["claims_registered"], entry["kinds_seen_but_not_registered"]), (1, ["fraud", "implied_covenant"]))

    def test_a_malformed_second_count_cannot_be_dropped_to_leave_exactly_one(self) -> None:
        analysis = self.fx.case().analysis
        two = self.fx.labels()
        two["claims"].append({"count_label": "Count IV", "category": "fraud", "disposition": "survived", "ground": "none",
                              **pin(analysis, "Count II survives the motion.")})
        self.fx.prepare(labels_beta=two, labels_gamma=two)
        entry = json.loads(self.fx.paths.registration.read_text())["cases"][CASE_ID]
        self.assertNotIn("fraud", [c["category"] for c in entry["claims"]])           # both labelers saw two fraud counts
        self.assertEqual(entry["kinds_seen_but_not_registered"], ["fraud"])
        one_bad = self.fx.labels(**{"Count I": ("dismissed", "bar_rejected")})          # the only fraud count, ruling malformed
        self.new_fixture().role_runs()
        self.fx.run("label", "delta-1", one_bad)
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        row = [r for r in self.fx.score()["rows"] if r["claim"] == "fraud"][0]
        self.assertEqual((row["outcome"], row["excluded_reason"]), ("excluded_label", "a labeler's ruling for a count of this kind was malformed"))

    def test_labelers_who_point_to_different_numbered_counts_do_not_agree(self) -> None:
        other_count = self.fx.labels()
        other_count["claims"][0]["count_label"] = "Count VII"
        self.fx.prepare(labels_gamma=other_count)
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        row = [r for r in self.fx.score()["rows"] if r["claim"] == "fraud"][0]
        self.assertEqual((row["outcome"], row["excluded_reason"]), ("excluded_label", "labelers point to different counts"))

    def test_on_which_counts_exist_the_formalizers_own_family_is_heard(self) -> None:
        self.fx.write_models("2026-01-31", **{"alpha-2": {"family": "alpha"}})
        self.fx.commit()
        self.fx.role_runs()
        self.fx.run("label", "alpha-2", self.fx.labels(kinds={"Count II": "fraud"}))   # the formalizer's vendor sees two fraud counts
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        rows = {r["claim"]: (r["outcome"], r["excluded_reason"]) for r in self.fx.score()["rows"]}
        self.assertEqual(rows["fraud"], ("excluded_label", "a labeler found more than one count of this kind"))
        self.assertEqual(rows["implied_covenant"], ("excluded_label", "a labeler found no count of this kind"))
        self.assertEqual(rows["promissory_estoppel"][0], "true_bar")                   # its ruling labels still do not count

    def test_the_formalizer_is_asked_the_same_questions_whatever_the_labelers_found(self) -> None:
        before = build_formalize_prompt(self.fx.case())
        self.fx.prepare(labels_gamma=self.fx.labels(kinds={"Count I": "other", "Count III": "other"}))
        self.assertEqual(build_formalize_prompt(self.fx.case()), before)
        for kind in QUESTIONS:
            self.assertIn(f'"category": "{kind}"', before)
        self.assertEqual([c["category"] for c in self.fx.claims()], ["implied_covenant"])   # the only kind both labelers found
        missing = self.fx.formalization()
        del missing["claims"][0]                                                              # leaves out fraud, which is not even scored here
        self.fx.run("formalize", "alpha-1", missing)
        self.assertEqual(self.fx.post(self.assert_registered())["counts"]["formalization_invalid"], 1)
        self.new_fixture().prepare()
        self.fx.run("formalize", "alpha-1", missing)
        self.assertEqual(self.fx.post(self.fx.score())["counts"]["formalization_invalid"], 3)   # all three kinds must be answered

    def test_records_left_unused_at_registration_are_listed_in_the_report(self) -> None:
        self.fx.role_runs()
        self.fx.run("label", "delta-1", self.fx.labels(**{"Count II": ("dismissed", "other_ground")}))   # a dissent
        models = json.loads(self.fx.paths.models.read_text())
        del models["models"]["delta-1"]                                                                   # ... then dropped from the list
        self.fx.paths.models.write_text(json.dumps(models))
        self.fx.commit()
        self.fx.register()
        report = self.assert_registered()
        unused = report["screening_and_labelling_records_not_used"][CASE_ID]
        self.assertEqual(len(unused), 1)
        self.assertIn("the model is not in MODELS.json", unused[0])

    def test_a_labeler_who_finds_no_count_of_a_kind_is_a_dissent(self) -> None:
        self.fx.role_runs()
        self.fx.run("label", "delta-1", self.fx.labels(kinds={"Count I": "other"}))   # delta says Count I is not fraud
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        rows = {r["claim"]: r for r in self.fx.score()["rows"]}
        self.assertEqual((rows["fraud"]["outcome"], rows["fraud"]["excluded_reason"]), ("excluded_label", "a labeler found no count of this kind"))
        self.assertEqual(rows["implied_covenant"]["outcome"], "true_pass")

    def test_claims_are_matched_by_kind_whatever_each_labeler_calls_the_count(self) -> None:
        renamed = self.fx.labels()
        for claim, name in zip(renamed["claims"], ("the fraud claim", "Second Cause of Action", "Counterclaim III")):
            claim["count_label"] = name
        self.fx.prepare(labels_gamma=renamed)
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        report = self.assert_registered()
        self.assertEqual((self.fx.post(report)["counts"]["true_bar"], self.fx.post(report)["counts"]["true_pass"]), (2, 1))
        row = [r for r in report["rows"] if r["claim"] == "fraud"][0]
        self.assertEqual(row["count_labels"], {"beta": "Count I", "gamma": "the fraud claim"})

    def test_a_family_is_one_word(self) -> None:
        doc = {"cutoff_buffer_days": 90, "models": {"x": {"family": "beta", "command": ["x"]}, "y": {"family": "Beta Cloud", "command": ["y"]}}}
        self.fx.paths.models.write_text(json.dumps(doc))
        models, _, problems = load_models(self.fx.paths.models)
        self.assertEqual(sorted(models), ["x"])
        self.assertTrue(any("one word" in p for p in problems))

    def test_nothing_a_labeler_wrote_reaches_the_formalizer(self) -> None:
        loud = self.fx.labels()
        for claim in loud["claims"]:
            claim["count_label"] = claim["count_label"] + " (DISMISSED)"
        self.fx.prepare(labels_beta=loud, labels_gamma=loud)
        prompt = build_formalize_prompt(self.fx.case())
        for leak in ("DISMISSED", "anti_reliance\"", "is dismissed", "survives the motion", "labels_by_family", "count_label"):
            self.assertNotIn(leak, prompt)
        self.assertEqual(normalize_count("Count Ⅰ"), "count i")
        self.assertEqual(normalize_count(None), "")

    def test_screener_and_labeler_runs_with_missing_or_wrong_fields_are_unusable_not_crashes(self) -> None:
        labels, no_kind = self.fx.labels(), self.fx.labels()
        labels["claims"][0]["disposition"] = ["dismissed"]
        del no_kind["claims"][1]["category"]
        no_label = self.fx.labels()
        del no_label["claims"][0]["count_label"]
        self.fx.run("screen", "alpha-1", {"case_ref": self.fx.case().case_ref})
        self.fx.run("screen", "beta-1", dict(self.fx.screening(), claims=[]))
        self.fx.run("screen", "gamma-1", self.fx.screening(), tools="web_search")
        self.fx.run("screen", "delta-1", self.fx.screening(), prompt=build_screen_prompt(self.fx.case()) + "\n(the court dismissed Count I)")
        self.fx.run("label", "beta-1", labels)
        self.fx.run("label", "gamma-1", no_kind)
        self.fx.run("label", "delta-1", no_label)
        notes = self.fx.register()["cases"][CASE_ID]["notes"]
        for fragment in ("ruling_revealed needs", "unexpected fields", "tools=none", "not the prompt this kit builds", "do not fit together",
                         "unknown kind of claim", "count_label in words"):
            self.assertTrue(any(fragment in n for n in notes), fragment)

    def test_labelers_who_disagree_exclude_the_claim_and_the_reason_is_reported(self) -> None:
        self.fx.prepare(labels_gamma=self.fx.labels(**{"Count I": ("dismissed", "other_ground"), "Count II": ("partial", "none")}))
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        s = self.fx.post(self.fx.score())
        self.assertEqual(s["counts"]["excluded_label"], 2)
        self.assertEqual(s["excluded_by_reason"], {"labelers disagree on the disposition": 1, "labelers disagree on the ground": 1})
        self.assertEqual(s["missed_bar_rate"]["n"], 1)

    def test_a_third_family_that_dissents_breaks_the_label(self) -> None:
        self.fx.role_runs()
        self.fx.run("label", "delta-1", self.fx.labels(**{"Count II": ("dismissed", "other_ground")}))
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.assertEqual(self.fx.post(self.fx.score())["counts"]["excluded_label"], 1)

    def test_models_of_one_family_that_disagree_cannot_be_chosen_between_by_name(self) -> None:
        models = {"beta-1": {"family": "beta"}, "beta-2": {"family": "beta"}, "beta-9": {"family": "beta"}, "gamma-1": {"family": "gamma"}}
        survived = {"count_label": "Count II", "category": "implied_covenant", "disposition": "survived", "ground": "bar_rejected", "quote": "q", "pinned": True}
        dismissed = dict(survived, disposition="dismissed", ground="other_ground")
        for first, second in (("beta-1", "beta-2"), ("beta-9", "beta-2")):
            by_family = labels_by_kind({first: [survived], second: [dismissed], "gamma-1": [survived]}, models)["implied_covenant"]
            consensus = label_consensus(by_family, exclude_family="alpha")
            self.assertFalse(consensus["confirmed"])
            self.assertEqual(consensus["why_not"], "models of one family disagree")
        note_only = labels_by_kind({"beta-1": [survived], "beta-2": [dict(survived, ground="bar_not_raised")], "gamma-1": [survived]}, models)["implied_covenant"]
        agreed = label_consensus(note_only, exclude_family="alpha")
        self.assertTrue(agreed["confirmed"])
        self.assertEqual(agreed["survivor_note"], "unclear")
        markers = labels_by_kind({"beta-1": [survived, dict(survived, count_label="Count V")], "gamma-1": [survived], "beta-9": []}, models)
        self.assertEqual(markers["implied_covenant"]["beta"]["disposition"], "__family_disagrees__")   # one beta model saw two, another none
        self.assertEqual(labels_by_kind({"beta-1": [survived, dict(survived, count_label="Count V")], "gamma-1": [survived]}, models)
                         ["implied_covenant"]["beta"]["disposition"], SEVERAL_COUNTS)
        self.assertEqual(labels_by_kind({"beta-1": [], "gamma-1": [survived]}, models)["implied_covenant"]["beta"]["disposition"], NO_COUNT)
        self.assertEqual(labels_by_kind({"beta-1": [], "gamma-1": []}, models), {})
        both_two = labels_by_kind({"beta-1": [survived, dict(survived, count_label="Count V")],
                                   "gamma-1": [survived, dict(survived, count_label="Count V")]}, models)
        self.assertEqual({e["disposition"] for e in both_two["implied_covenant"].values()}, {SEVERAL_COUNTS})

    def test_the_formalizers_own_family_never_labels_its_claims(self) -> None:
        lab = {"disposition": "survived", "ground": "bar_rejected"}
        by_family = {"alpha": lab, "beta": lab}
        self.assertFalse(label_consensus(by_family, exclude_family="alpha")["confirmed"])
        self.assertTrue(label_consensus(by_family, exclude_family="gamma")["confirmed"])
        self.assertFalse(label_consensus({"beta": lab, "gamma": dict(lab, disposition="dismissed", ground="other_ground")}, "alpha")["confirmed"])
        self.assertEqual(label_consensus({}, "alpha")["why_not"], "fewer than two other families labelled a count of this kind with a quote from the text")
        self.assertEqual(label_consensus({"alpha": lab}, "alpha")["why_not"], "fewer than two other families labelled a count of this kind with a quote from the text")

    def test_label_quotes_must_come_from_the_analysis_region(self) -> None:
        labels = self.fx.labels()
        labels["claims"][0].update(pin(self.fx.case().facts, "Count I alleges fraud based on the funding email"))
        self.fx.role_runs(labels_beta=labels)
        self.assertTrue(any("ANALYSIS region" in n for n in self.fx.register()["cases"][CASE_ID]["notes"]))

    def test_a_ground_must_fit_the_kind_of_count(self) -> None:
        confirmed = {"confirmed": True, "disposition": "dismissed", "ground": "contract_governs_bars_estoppel", "why_not": None}
        self.assertEqual(sc.court_class(confirmed, "fraud"), ("excluded", "the ground does not fit the count's category"))
        self.assertEqual(sc.court_class(confirmed, "promissory_estoppel"), ("disposed_in_coverage", None))
        self.assertEqual(sc.court_class(dict(confirmed, disposition="split_by_source", ground="anti_reliance"), "implied_covenant")[0], "excluded")
        self.assertEqual(sc.court_class(dict(confirmed, disposition="partial", ground=None), "fraud")[0], "excluded")
        for ground in ("implied_covenant_no_gap_or_duplicative", "integration_clause_bars_promissory_fraud", "other_ground"):
            self.assertEqual(sc.court_class(dict(confirmed, ground=ground), "fraud")[0], "disposed_outside_coverage")

    def test_a_fraud_count_split_by_source_is_scored_as_two_parts(self) -> None:
        split = self.fx.labels(**{"Count I": ("split_by_source", "anti_reliance")})
        mixed = {"answer": "yes", **pin(self.fx.case().facts, "has not relied on any statement outside this Agreement")}
        for answers, expected in (({"statement_in_contract": mixed}, ["true_bar", "true_pass"]),      # reads the count as mixed
                                  ({}, ["true_bar", "false_bar"]),                                    # reads it as all outside the contract
                                  ({"statement_in_contract": mixed, "anti_reliance_clause": dict(NA)}, ["missed_bar", "true_pass"])):
            fx = self.new_fixture()
            fx.prepare(labels_beta=split, labels_gamma=split)
            fx.run("formalize", "alpha-1", fx.formalization(Count_I=answers))
            rows = [r for r in fx.score()["rows"] if r["claim"] == "fraud"]
            self.assertEqual([r["part"] for r in rows], ["outside_contract", "contract_representations"])
            self.assertEqual([r["outcome"] for r in rows], expected)
            self.assertEqual([r["survivor_note"] for r in rows], [None, "split_contract_part"])
            self.assertEqual(sum(r["questions_asked"] for r in rows), 3)
            summary = fx.post(fx.score())
            # The automatic part of a split count is kept out of the "bar was argued" rate.
            self.assertEqual(summary["false_bar_rate_where_the_bar_was_argued"]["n"], 1)
            self.assertEqual(summary["false_bar_rate_by_what_the_court_did_with_the_bar"]["split_contract_part"]["n"], 1)
            self.assertEqual(summary["scored_rows_from_fraud_counts_decided_by_source"], 2)

    def test_a_fraud_count_dismissed_in_full_for_a_different_reason_on_each_part(self) -> None:
        both = self.fx.labels(**{"Count I": ("dismissed_by_source", "anti_reliance")})
        mixed = {"answer": "yes", **pin(self.fx.case().facts, "has not relied on any statement outside this Agreement")}
        for answers, expected in (({"statement_in_contract": mixed}, ["true_bar", "outside_coverage"]),
                                  ({}, ["true_bar", "barred_where_court_used_unmodelled_ground"]),
                                  ({"statement_in_contract": mixed, "anti_reliance_clause": dict(NA)}, ["missed_bar", "outside_coverage"])):
            fx = self.new_fixture()
            fx.prepare(labels_beta=both, labels_gamma=both)
            fx.run("formalize", "alpha-1", fx.formalization(Count_I=answers))
            rows = [r for r in fx.score()["rows"] if r["claim"] == "fraud"]
            self.assertEqual([r["outcome"] for r in rows], expected)
        bad = self.fx.labels(**{"Count II": ("dismissed_by_source", "anti_reliance")})
        self.new_fixture().prepare(labels_beta=bad, labels_gamma=bad)
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        row = [r for r in self.fx.score()["rows"] if r["claim"] == "implied_covenant"][0]
        self.assertEqual((row["outcome"], row["excluded_reason"]), ("excluded_label", "the ruling does not fit the count's category"))


class TestEngineAdapterAndScoring(unittest.TestCase):
    FRAUD = dict(statement_in_contract="no", anti_reliance_clause="yes", omission_theory="no")
    COVENANT = dict(express_right="yes", exercised_per_terms="yes", discretion_conferred="no", bad_faith_use_alleged="no",
                    express_breach_also_pleaded="no")
    ESTOPPEL = dict(contract_undisputed="yes", contract_governs_promise="yes", integration_clause="yes", promise_before_signing="yes")

    def run_engine(self, category: str, part: str | None = None, **kw) -> dict:
        return engine_result("t", category, {q: {"answer": a, "quote": "", "offset": -1} for q, a in kw.items()}, part=part)

    def test_fraud(self) -> None:
        self.assertEqual(self.run_engine("fraud", **self.FRAUD), {"engine": "barred", "rules": ["R1_ANTI_RELIANCE_BAR"], "note": "", "flags": []})
        # Fraud about the contract's own representations is not barred by an anti-reliance clause.
        self.assertEqual(self.run_engine("fraud", **{**self.FRAUD, "statement_in_contract": "yes"})["engine"], "not_barred")
        self.assertEqual(self.run_engine("fraud", part="outside_contract", **{**self.FRAUD, "statement_in_contract": "yes"})["engine"], "barred")
        for clause in ("no", "not_addressed"):
            self.assertEqual(self.run_engine("fraud", **{**self.FRAUD, "anti_reliance_clause": clause})["engine"], "not_barred")
        self.assertEqual(self.run_engine("fraud", **{**self.FRAUD, "anti_reliance_clause": "disputed"})["engine"], "open")
        for where in ("disputed", "not_addressed"):
            self.assertEqual(self.run_engine("fraud", **{**self.FRAUD, "statement_in_contract": where})["engine"], "open")

    def test_implied_covenant(self) -> None:
        self.assertEqual(self.run_engine("implied_covenant", **self.COVENANT)["rules"], ["R2_EXPRESS_RIGHT_BAR"])
        for exercised in ("no", "disputed", "not_addressed"):
            self.assertEqual(self.run_engine("implied_covenant", **{**self.COVENANT, "exercised_per_terms": exercised})["engine"], "open")
        for right in ("no", "not_addressed"):
            self.assertEqual(self.run_engine("implied_covenant", **{**self.COVENANT, "express_right": right})["engine"], "not_barred")

    def test_promissory_estoppel(self) -> None:
        self.assertEqual(self.run_engine("promissory_estoppel", **self.ESTOPPEL)["rules"], ["R3_INTEGRATION_BAR"])
        for q in self.ESTOPPEL:
            for other in ("no", "disputed", "not_addressed"):
                self.assertNotEqual(self.run_engine("promissory_estoppel", **{**self.ESTOPPEL, q: other})["engine"], "barred", (q, other))

    def test_known_gaps_are_flagged_and_never_change_the_engines_answer(self) -> None:
        discretion = self.run_engine("implied_covenant", **{**self.COVENANT, "discretion_conferred": "yes", "bad_faith_use_alleged": "yes"})
        self.assertEqual((discretion["engine"], discretion["flags"]), ("barred", ["discretionary_right"]))
        self.assertEqual(self.run_engine("implied_covenant", **{**self.COVENANT, "discretion_conferred": "yes"})["flags"], [])
        also = self.run_engine("implied_covenant", **{**self.COVENANT, "exercised_per_terms": "disputed", "express_breach_also_pleaded": "yes"})
        self.assertEqual((also["engine"], also["flags"]), ("open", ["express_breach_also_pleaded"]))
        omission = self.run_engine("fraud", **{**self.FRAUD, "omission_theory": "yes"})
        self.assertEqual((omission["engine"], omission["flags"]), ("barred", ["omission_theory"]))
        narrow = self.run_engine("promissory_estoppel", **{**self.ESTOPPEL, "integration_clause": "no", "promise_before_signing": "no"})
        self.assertEqual((narrow["engine"], narrow["flags"]), ("not_barred", ["no_integration_clause", "promise_not_before_signing"]))
        self.assertEqual(self.run_engine("promissory_estoppel", **{**self.ESTOPPEL, "integration_clause": "not_addressed"})["flags"], ["no_integration_clause"])
        self.assertEqual(self.run_engine("promissory_estoppel", **{**self.ESTOPPEL, "contract_undisputed": "disputed"})["flags"],
                         ["contract_status_not_established"])
        unknown_timing = self.run_engine("promissory_estoppel", **{**self.ESTOPPEL, "promise_before_signing": "not_addressed"})
        self.assertEqual((unknown_timing["engine"], unknown_timing["flags"]), ("not_barred", ["promise_timing_not_shown"]))
        self.assertEqual(self.run_engine("promissory_estoppel", **self.ESTOPPEL)["flags"], [])
        row = dict(case_id="c", ground=None, excluded_reason=None, questions_asked=3, questions_not_addressed=0)
        rows = [dict(row, outcome="missed_bar", court="disposed_in_coverage", engine="not_barred", flags=narrow["flags"], survivor_note=None),
                dict(row, outcome="false_bar", court="proceed", engine="barred", flags=discretion["flags"], survivor_note="bar_not_raised")]
        summary = sc.summarize(rows)
        self.assertEqual(summary["missed_bars_by_known_gap"], {"no_integration_clause": 1, "promise_not_before_signing": 1})
        self.assertEqual(summary["false_bars_by_known_gap"], {"discretionary_right": 1})
        self.assertEqual(summary["false_bar_rate_where_the_bar_was_argued"]["n"], 0)

    def test_no_contract_term_is_defaulted_from_the_sample_contract(self) -> None:
        packet = json.loads((ROOT / "clause" / "CLAUSE_PACKET.json").read_text())
        self.assertTrue(packet["has_explicit_anti_reliance_clause"])  # the sample contract has one
        self.assertEqual(self.run_engine("fraud", **{**self.FRAUD, "anti_reliance_clause": "not_addressed"})["engine"], "not_barred")

    def test_only_barred_counts_as_barred(self) -> None:
        for engine in ("open", "not_barred"):
            self.assertEqual(sc.classify("proceed", None, {"engine": engine, "rules": []}), "true_pass")
            self.assertEqual(sc.classify("disposed_in_coverage", "anti_reliance", {"engine": engine, "rules": []}), "missed_bar")
            self.assertEqual(sc.classify("disposed_outside_coverage", "other_ground", {"engine": engine, "rules": []}), "outside_coverage")

    def test_a_bar_for_the_wrong_reason_is_not_agreement(self) -> None:
        wrong = {"engine": "barred", "rules": ["R3_INTEGRATION_BAR"]}
        self.assertEqual(sc.classify("disposed_in_coverage", "anti_reliance", wrong), "barred_on_other_ground")
        self.assertEqual(sc.classify("disposed_outside_coverage", "other_ground", wrong), "barred_where_court_used_unmodelled_ground")

    def test_exact_intervals(self) -> None:
        lo, hi = sc.clopper_pearson(0, 10)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.3085, places=4)
        lo, hi = sc.clopper_pearson(1, 10)
        self.assertAlmostEqual(lo, 0.0025, places=4)
        self.assertAlmostEqual(hi, 0.4450, places=4)
        self.assertEqual(sc.clopper_pearson(0, 0), (0.0, 1.0))
        self.assertEqual(sc.clopper_pearson(5, 5)[1], 1.0)
        self.assertEqual(sc.claims_needed_for_upper_bound(0.05), 72)
        self.assertLess(sc.clopper_pearson(0, 72)[1], 0.05)
        self.assertGreater(sc.clopper_pearson(0, 71)[1], 0.05)
        lo, hi = sc.clopper_pearson(2500, 5000)  # large samples must not overflow
        self.assertTrue(0.48 < lo < 0.5 < hi < 0.52)
        rate = sc._rate(1, 3)
        self.assertLessEqual(rate["ci95"][0], sc.clopper_pearson(1, 3)[0])  # rounded outward
        self.assertGreaterEqual(rate["ci95"][1], sc.clopper_pearson(1, 3)[1])


class TestWiring(BacktestCase):
    """Checks that each defence is actually connected, found by removing them one at a time."""

    def test_a_labeler_from_the_formalizers_family_does_not_count_in_scoring(self) -> None:
        self.fx.write_models("2026-01-31", **{"alpha-2": {"family": "alpha"}})
        self.fx.commit()
        self.fx.run("screen", "alpha-1", self.fx.screening())
        self.fx.run("screen", "beta-1", self.fx.screening())
        self.fx.run("label", "alpha-2", self.fx.labels())
        self.fx.run("label", "beta-1", self.fx.labels())
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        s = self.fx.post(self.assert_registered())
        self.assertEqual(s["counts"]["excluded_label"], 3)
        self.assertEqual(s["excluded_by_reason"], {"fewer than two other families labelled a count of this kind with a quote from the text": 3})

    def test_a_broken_case_file_or_model_list_added_later_unregisters(self) -> None:
        self.fx.prepare()
        (self.fx.paths.cases / "extra.json").write_text("{}")
        self.fx.commit()
        self.assert_unregistered("extra.json")

    def test_loaded_code_outside_the_frozen_files_unregisters(self) -> None:
        self.fx.prepare()
        with mock.patch.object(sc, "_unfrozen_modules", lambda paths, frozen: ["hidden/hook.py"]):
            self.assert_unregistered("repository code is loaded that registration does not cover: hidden/hook.py")

    def test_a_later_labelling_run_is_never_scored_as_the_formalizer_run(self) -> None:
        self.fx.prepare()
        self.fx.run("label", "alpha-1", self.fx.labels())
        self.fx.run("screen", "alpha-1", self.fx.screening())
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.assertEqual(self.fx.post(self.assert_registered())["counts"]["true_bar"], 2)

    def test_role_answers_are_checked_field_by_field(self) -> None:
        from backtest.schema import validate_labels, validate_screen
        case = self.fx.case()
        self.assertEqual(validate_screen(case, self.fx.screening())[0], [])
        self.assertTrue(validate_screen(case, dict(self.fx.screening(), case_ref="case-000000000000"))[0])
        self.assertTrue(validate_screen(case, dict(self.fx.screening(), extra=1))[0])
        self.assertTrue(validate_screen(case, {"case_ref": case.case_ref, "ruling_revealed": {"answer": "maybe"}})[0])
        self.assertTrue(validate_screen(case, [])[0])
        self.assertTrue(validate_labels(case, dict(self.fx.labels(), case_ref="x"))[0])
        twice = self.fx.labels()
        twice["claims"].append(dict(twice["claims"][0], count_label="count i."))
        self.assertTrue(any("appears twice" in p for p in validate_labels(case, twice)[0]))
        for disposition, ground in (("survived", "anti_reliance"), ("survived", "none"), ("dismissed", "bar_rejected"), ("dismissed", "none"),
                                    ("split_by_source", "other_ground"), ("dismissed_by_source", "other_ground"), ("partial", "anti_reliance")):
            fatal, cleaned, notes = validate_labels(case, self.fx.labels(**{"Count I": (disposition, ground)}))
            self.assertEqual((fatal, len(cleaned["claims"]), len(notes)), ([], 3, 1), (disposition, ground))
            self.assertEqual(cleaned["claims"][0]["disposition"], UNUSABLE_LABEL)   # kept as a count of its kind, ruling unusable

    def test_formalizer_answers_are_checked_field_by_field(self) -> None:
        from backtest.formalize import validate_formalization
        self.fx.prepare()
        case = self.fx.case()
        good = self.fx.formalization()
        self.assertEqual(validate_formalization(case, good)[0], [])
        self.assertTrue(validate_formalization(case, dict(good, case_ref="x"))[0])
        for damage in ({"answer": "maybe"}, {"answer": "not_addressed", "comment": "x"}, "yes", {"answer": ["yes"]}):
            bad = self.fx.formalization(Count_I={"omission_theory": damage})
            self.assertTrue(validate_formalization(case, bad)[0], damage)
        extra = self.fx.formalization()
        extra["claims"][0]["confidence"] = "high"
        self.assertTrue(validate_formalization(case, extra)[0])
        self.assertEqual(engine_result("t", "implied_covenant", {q: {"answer": "disputed" if q == "express_right" else "yes"}
                                                                  for q in QUESTIONS["implied_covenant"]})["engine"], "open")

    def test_a_bar_under_the_wrong_rule_counts_as_a_miss(self) -> None:
        row = dict(case_id="c", ground="anti_reliance", excluded_reason=None, questions_asked=3, questions_not_addressed=0, flags=[],
                   survivor_note=None, outcome="barred_on_other_ground", court="disposed_in_coverage", engine="barred")
        self.assertEqual(self.rate(sc.summarize([row]), "missed_bar_rate"), (1, 1))
        self.assertEqual(self.rate(sc.summarize([row]), "cases_with_a_missed_bar"), (1, 1))


class TestFourthReview(BacktestCase):
    def test_a_repository_that_once_dropped_run_records_cannot_register(self) -> None:
        self.fx.role_runs()
        stale = sorted(self.fx.paths.runs.glob("*.json"))[0]
        self.fx.sh("rm", "-q", str(stale))
        self.fx.commit()
        with self.assertRaisesRegex(ValueError, "Start a new repository for each backtest"):
            sc.register(self.fx.paths)

    def test_a_do_over_can_be_carried_out_with_the_run_command(self) -> None:
        self.fx.prepare()
        (self.fx.root / ".answers" / "alpha-1").write_text(json.dumps(self.fx.formalization()))
        self.assertEqual(sc.run_role(self.fx.paths, "formalize", CASE_ID, "alpha-1")[0], 0)
        self.fx.commit()
        self.assertEqual(sc.run_role(self.fx.paths, "formalize", CASE_ID, "alpha-1")[0], 1)
        self.fx.register(supersede=True)
        self.assertEqual(sc.run_role(self.fx.paths, "formalize", CASE_ID, "alpha-1")[0], 0)   # a new registration, a new first run
        self.fx.commit()
        report = self.assert_registered()
        self.assertTrue(report["do_over"])
        self.assertEqual(self.fx.post(report)["counts"]["true_bar"], 2)

    def test_run_refuses_a_screener_or_formalizer_that_has_tools(self) -> None:
        self.fx.write_models("2026-01-31", **{"delta-1": {"family": "delta", "tools": "web_search"}})
        code, message = sc.run_role(self.fx.paths, "screen", CASE_ID, "delta-1")
        self.assertEqual(code, 1)
        self.assertIn("without tools", message)
        self.assertEqual(list(self.fx.paths.runs.glob("*.json")), [])
        (self.fx.root / ".answers" / "delta-1").write_text("{}")
        self.assertEqual(sc.run_role(self.fx.paths, "label", CASE_ID, "delta-1")[0], 0)        # a labeler may have tools

    def test_a_models_command_can_be_tried_without_burning_its_run(self) -> None:
        (self.fx.root / ".answers" / "alpha-1").write_text("READY")
        self.assertEqual(sc.try_model(self.fx.paths, "alpha-1"), (0, "exit code 0; it printed: 'READY' "))
        self.fx.write_models("2026-01-31", **{"delta-1": {"family": "delta", "command": ["/no/such/program"]}})
        self.assertEqual(sc.try_model(self.fx.paths, "delta-1")[0], 1)
        self.assertEqual(list(self.fx.paths.runs.glob("*.json")), [])

    def test_a_label_without_a_quote_can_still_dissent_but_cannot_agree(self) -> None:
        unquoted = self.fx.labels(**{"Count II": ("dismissed", "other_ground")})
        for claim in unquoted["claims"]:
            claim["quote"] = "words the court never wrote in this opinion"
        self.fx.role_runs()
        self.fx.run("label", "delta-1", unquoted)
        self.fx.register()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        s = self.fx.post(self.assert_registered())
        self.assertEqual(s["excluded_by_reason"], {"labelers disagree on the disposition": 1})   # the dissent on Count II stands
        self.assertEqual(s["counts"]["true_bar"], 2)                                             # its agreement elsewhere is not needed
        only_one_quoted = self.new_fixture()
        only_one_quoted.run("screen", "alpha-1", only_one_quoted.screening())
        only_one_quoted.run("screen", "beta-1", only_one_quoted.screening())
        weak = only_one_quoted.labels()
        for claim in weak["claims"]:
            claim["quote"] = "words the court never wrote in this opinion"
        only_one_quoted.run("label", "beta-1", only_one_quoted.labels())
        only_one_quoted.run("label", "gamma-1", weak)
        only_one_quoted.register()
        only_one_quoted.run("formalize", "alpha-1", only_one_quoted.formalization())
        self.assertEqual(only_one_quoted.post(only_one_quoted.score())["counts"]["excluded_label"], 3)

    def test_extra_files_among_cases_and_opinions_are_frozen_too(self) -> None:
        self.fx.prepare()
        (self.fx.root / "backtest/opinions/extra.txt").write_text("a second opinion nobody mentioned")
        self.fx.commit()
        self.assert_unregistered("frozen files changed since registration: backtest/opinions/extra.txt")

    def test_whatever_stops_the_scorer_gives_an_unregistered_report(self) -> None:
        self.fx.prepare()
        self.fx.paths.history.write_bytes(b"\xff\xfe not text")
        self.assertEqual(self.fx.score()["registration"], "UNREGISTERED")
        with mock.patch.object(sc, "freeze", side_effect=RuntimeError("boom")):
            self.assert_unregistered("the scorer could not finish (RuntimeError: boom)")
        self.assertTrue(load_case(self.fx.root / CASE_FILE, self.fx.root)[0])
        self.fx.write_case(decision_date="2024-W01-1")
        self.assertIsNone(load_case(self.fx.root / CASE_FILE, self.fx.root)[0])


class TestOutsider(unittest.TestCase):
    """An outsider scores the operator's repository with their own copy of the kit."""

    def test_the_outsiders_kit_scores_the_operators_records_and_never_runs_their_code(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        template = Fixture(str(Path(tmp.name) / "template"), git=False) if (Path(tmp.name) / "template").mkdir() is None else None
        names = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "registration*.json*")

        def skip(folder: str, entries: list[str]) -> set[str]:
            # The kit's own report is left out; any other file called REPORT.json (an experiment's
            # output kept in the repository) is part of the code an outsider compares against.
            dropped = set(names(folder, entries))
            if Path(folder).resolve() == (ROOT / "backtest").resolve():
                dropped |= {"REPORT.json"} & set(entries)
            return dropped

        root = Path(tmp.name) / "op"
        shutil.copytree(ROOT, root, ignore=skip)                         # the operator's repository: a full copy of the kit
        for folder in ("cases", "opinions", "runs"):
            for path in (root / "backtest" / folder).glob("*"):
                if path.name != "README.md":
                    path.unlink()
        fx = template                                                    # reuse the fixture's helpers on the full copy
        fx.root, fx.paths = root, sc.Paths(root=root, code_root=root)
        (root / ".answers").mkdir()
        (root / ".answers" / "model.py").write_text(MODEL_SCRIPT.replace("/ '.answers'", ""))
        fx.command = lambda model: [sys.executable, str(root / ".answers" / "model.py"), model]
        (root / "backtest/opinions/synthetic-1.txt").write_bytes(OPINION.encode())
        fx.write_case()
        fx.write_models("2026-01-31")
        fx.git = True
        fx.sh("init", "-q")
        fx.commit()
        fx.prepare()
        fx.run("formalize", "alpha-1", fx.false_bar_formalization())
        outsider = sc.Paths(root=root, code_root=ROOT)                   # their records, this kit's code
        honest = sc.score(outsider)
        self.assertEqual(honest["registration"], "REGISTERED", honest["registration_notes"])
        self.assertEqual(honest["by_model"]["alpha-1"]["post_cutoff"]["false_bar_rate"]["k"], 1)
        # The operator now commits a module that would rewrite the result if their copy were run.
        (root / "json.py").write_text("raise SystemExit('the operator code ran')\n")
        fx.commit()
        again = sc.score(outsider)
        self.assertEqual(again["by_model"]["alpha-1"]["post_cutoff"]["false_bar_rate"]["k"], 1)   # unaffected: it was never imported
        # And if the operator had changed the kit itself before registering, the outsider's kit would not match it.
        (root / "json.py").unlink()
        (root / "backtest" / "formalize.py").write_text((root / "backtest" / "formalize.py").read_text() + "\n# tuned\n")
        fx.commit()
        fx.register(supersede=True)
        mismatch = sc.score(outsider)
        self.assertEqual(mismatch["registration"], "UNREGISTERED")
        self.assertTrue(any("frozen files changed since registration: backtest/formalize.py" in n for n in mismatch["registration_notes"]),
                        mismatch["registration_notes"])


class TestContamination(BacktestCase):
    def test_no_published_cutoff_means_no_headline(self) -> None:
        fx = self.new_fixture(cutoff=None)
        fx.prepare()
        fx.run("formalize", "alpha-1", fx.formalization())
        report = fx.score()
        self.assertEqual(fx.post(report)["false_bar_rate"]["n"], 0)
        self.assertEqual(fx.post(report, group="cutoff_unknown")["counts"]["true_bar"], 2)

    def test_a_decision_inside_the_buffer_is_not_post_cutoff(self) -> None:
        models = {"m": {"training_cutoff": "2026-07-01"}}
        self.assertEqual(sc.cutoff_group("2026-09-29", "m", models, 90), "pre_cutoff")
        self.assertEqual(sc.cutoff_group("2026-09-30", "m", models, 90), "post_cutoff")
        self.assertEqual(sc.cutoff_group("2026-09-30", "unlisted", models, 90), "cutoff_unknown")

    def test_the_model_registry_is_checked_for_form(self) -> None:
        def load(models: dict, buffer_days=90):
            self.fx.paths.models.write_text(json.dumps({"cutoff_buffer_days": buffer_days, "models": models}))
            return load_models(self.fx.paths.models)
        models, _, problems = load({"d": {"family": "delta", "command": ["x"], "training_cutoff": "2020-01-01", "cutoff_source": None}})
        self.assertIsNone(models["d"]["training_cutoff"])
        self.assertTrue(any("cutoff_source" in p for p in problems))
        self.assertTrue(any("command" in p for p in load({"d": {"family": "delta"}})[2]))
        self.assertTrue(any("between 0 and 3650" in p for p in load({}, buffer_days=10**12)[2]))
        self.fx.paths.models.write_text("[" * 100000)
        self.assertTrue(load_models(self.fx.paths.models)[2])

    def test_results_are_never_pooled_across_models(self) -> None:
        self.fx.write_models("2026-01-31", **{"delta-1": {"family": "delta", "formalizer": True}})
        self.fx.commit()
        self.fx.prepare()
        self.fx.run("formalize", "alpha-1", self.fx.formalization())
        self.fx.run("formalize", "delta-1", self.fx.all_not_addressed())
        report = self.assert_registered()
        self.assertEqual(set(report["by_model"]), {"alpha-1", "delta-1"})
        self.assertEqual(self.fx.post(report)["missed_bar_rate"]["k"], 0)
        self.assertEqual(self.fx.post(report, "delta-1", "cutoff_unknown")["missed_bar_rate"]["k"], 2)


if __name__ == "__main__":
    unittest.main()
