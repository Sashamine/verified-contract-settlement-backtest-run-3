"""Tests for the FrameGraph rule-graph engine (`mechanism/rule_graph.py`) and its wiring into the
claim pruner. None of these tests needs Lean.

Three things are established here:

1. The rewritten pruner reproduces the old hand-coded pruner exactly: on every stored scenario
   claim (and against the frozen `eval/RESULTS.json`), and on thousands of generated claims.
2. The graph view behaves as designed: sourced bars, applicability conditions, defeaters, the five
   statuses, coverage, authority and attestation policies.
3. A recorded derivation is exactly what a fresh run of the same inputs produces, so tampering is
   detected. That is reproducibility, not proof that the rules are right.
"""
from __future__ import annotations

import copy
import json
import random
import shutil
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from eval.run_bakeoff import docket, typed_claim
from mechanism import claim_pruner
from mechanism.claim_pruner import evaluate_claim_graph, prune_claims_graph, replay_graph_evaluation
from mechanism.frame_graph import (
    PinnedContractTermNode,
    PinnedFactNode,
    evaluate_claim_against_rule_graph,
    explanation_report,
)
from mechanism.rule_graph import (
    BARRED,
    NOT_ASSESSED,
    OPEN,
    STANDING,
    UNSUPPORTED,
    EvaluationPolicy,
    check_derivation_consistency,
    explain,
    load_rule_graph,
    proposition_sha256,
    resolve_bar_condition,
    verify_precedent_pin,
)
from shared.schema import (
    VALID_CLAIM_TYPES,
    VALID_FACT_STATUSES,
    CapTableAndDisputeContext,
    ClausePacket,
    FactualPremise,
    PrecedentEntry,
    TypedClaim,
)
from tests.fixtures import legacy_claim_pruner

ROOT = Path(__file__).resolve().parent.parent


def _read(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


CLAUSE = ClausePacket.from_dict(_read("clause/CLAUSE_PACKET.json"))
ENTRIES = [PrecedentEntry.from_dict(e) for e in _read("cases/CASES.json")["entries"]]
INDEX = {e.entry_id: e for e in ENTRIES}
SCENARIOS = _read("eval/SCENARIOS.json")
CTX = CapTableAndDisputeContext(**SCENARIOS[0]["context"])


def make_claim(claim_type: str, cited=(), required=(), premises=(), claimant="founder", **kw) -> TypedClaim:
    return TypedClaim(
        claim_id=kw.pop("claim_id", "c1"),
        claimant=claimant,
        claim_type=claim_type,
        cited_entry_ids=list(cited),
        required_elements=list(required),
        premises=[FactualPremise(pid, "d", status) for pid, status in premises],
        gross_damages_cents=kw.pop("gross", 10_000_000),
        disputed_unvested_shares=kw.pop("unvested", 0),
        disputed_vested_shares=kw.pop("vested", 0),
        merits_win_prob_bps=kw.pop("prob", 5000),
    )


class TestCompatEquivalence(unittest.TestCase):
    """The rewritten engine must give the old engine's answers."""

    def test_stored_scenarios_match_legacy_and_frozen_results(self) -> None:
        frozen = _read("eval/RESULTS.json")["scenarios"]
        checked = 0
        for scenario, frozen_row in zip(SCENARIOS, frozen):
            ctx = CapTableAndDisputeContext(**scenario["context"])
            for arm in ("clean", "bluffed"):
                claims = [typed_claim(c) for c in docket(scenario, arm)["claims"]]
                new = [asdict(e) for e in claim_pruner.prune_claims(claims, CLAUSE, ctx, ENTRIES)]
                old = [asdict(e) for e in legacy_claim_pruner.prune_claims(claims, CLAUSE, ctx, ENTRIES)]
                self.assertEqual(new, old, f"{ctx.scenario_id}/{arm} differs from the legacy pruner")
                self.assertEqual(new, frozen_row[arm]["evaluations"], f"{ctx.scenario_id}/{arm} differs from frozen results")
                checked += len(new)
        self.assertEqual(checked, 19)

    def test_generated_claims_match_legacy(self) -> None:
        rng = random.Random(20261208)
        types = sorted(VALID_CLAIM_TYPES)
        holdings = [e for e in ENTRIES if e.voice == "holding"]
        all_elements = sorted({el for e in ENTRIES for el in e.required_elements}) + ["x1", "x2"]
        statuses = sorted(VALID_FACT_STATUSES)
        admitted = refused = 0
        for i in range(6000):
            clause = replace(
                CLAUSE,
                has_explicit_anti_reliance_clause=rng.random() < 0.5,
                has_integration_clause=rng.random() < 0.5,
                express_repurchase_call_right=rng.random() < 0.5,
                cure_notice_required_for_cause=rng.random() < 0.7,
                cure_window_days=rng.choice([0, 10, 15, 30]),
                indemnity_basket_type=rng.choice(["deductible", "tipping"]),
                indemnity_survival_days=rng.choice([100, 540]),
            )
            ctx = replace(
                CTX,
                written_cure_notice_given=rng.random() < 0.6,
                cure_days_afforded=rng.choice([0, 10, 15, 40]),
                days_since_closing=rng.choice([50, 300, 600]),
            )
            subset = rng.sample(ENTRIES, rng.randint(0, len(ENTRIES)))
            index = {e.entry_id: e for e in subset}
            claim_type = rng.choice(types)
            if i % 2 == 0:
                # Well-formed: cite a holding and cover every element with a usable premise.
                cited = [h.entry_id for h in rng.sample(holdings, rng.randint(0, 2))]
                required = rng.sample(all_elements, rng.randint(0, 2))
                needed = set(required)
                for cid in cited:
                    needed.update(INDEX[cid].required_elements)
                premises = [
                    FactualPremise(el, "d", rng.choice(["verified_exhibit", "stipulated", "disputed"]), None,
                                   rng.choice([None, None, "founder", "investor"]))
                    for el in sorted(needed)
                ]
                claimant = rng.choice(["founder", "investor"])
            else:
                cited = rng.sample(sorted(INDEX) + ["no_such_entry"], rng.randint(0, 3))
                required = rng.sample(all_elements, rng.randint(0, 3))
                premises = [
                    FactualPremise(rng.choice(all_elements), "d", rng.choice(statuses + ["weird"]), None,
                                   rng.choice([None, "founder", "investor", "other"]))
                    for _ in range(rng.randint(0, 4))
                ]
                claimant = rng.choice(["founder", "investor", "alien"])
                if rng.random() < 0.1:
                    claim_type = "bogus_type"
            claim = TypedClaim(
                f"g{i}", claimant, claim_type, cited, required, premises,
                rng.choice([0, 4_000_000, 5_000_000, 9_000_000, 60_000_000]),
                rng.choice([0, 5_000, 20_000]), rng.choice([0, 10_000, 80_000]),
                rng.choice([0, 3000, 6500, 9500]),
            )
            new = asdict(claim_pruner.evaluate_claim(claim, clause, ctx, index))
            old = asdict(legacy_claim_pruner.evaluate_claim(claim, clause, ctx, index))
            self.assertEqual(new, old, f"generated claim {i} differs: {claim}")
            admitted += new["admitted"]
            refused += not new["admitted"]
        # The comparison is only meaningful if both outcomes are well represented.
        self.assertGreater(admitted, 500)
        self.assertGreater(refused, 500)

    def test_free_text_is_still_rejected(self) -> None:
        with self.assertRaises(TypeError):
            claim_pruner.evaluate_claim("the founder was wronged", CLAUSE, CTX, INDEX)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            evaluate_claim_graph("the founder was wronged", CLAUSE, CTX, INDEX)  # type: ignore[arg-type]

    def test_cure_fields_are_only_read_for_cause_claims(self) -> None:
        ctx = replace(CTX, cure_days_afforded=None)  # type: ignore[arg-type]
        claim = make_claim("wrongful_termination_acceleration", required=["e"], premises=[("e", "stipulated")])
        new = asdict(claim_pruner.evaluate_claim(claim, CLAUSE, ctx, INDEX))
        old = asdict(legacy_claim_pruner.evaluate_claim(claim, CLAUSE, ctx, INDEX))
        self.assertEqual(new, old)
        self.assertTrue(new["admitted"])

    def test_malformed_precedent_entry_behaves_as_before(self) -> None:
        hexion = INDEX["hexion-2008-h1-mae-durational"]
        index = {"h": replace(hexion, entry_id="h", required_elements=None)}  # type: ignore[arg-type]
        claim = make_claim("material_adverse_effect_excuse", required=["e"], premises=[("e", "stipulated")])
        new = asdict(claim_pruner.evaluate_claim(claim, CLAUSE, CTX, index))
        old = asdict(legacy_claim_pruner.evaluate_claim(claim, CLAUSE, CTX, index))
        self.assertEqual(new, old)
        self.assertFalse(new["admitted"])

    def test_pruner_has_no_hand_coded_doctrine_left(self) -> None:
        source = (ROOT / "mechanism" / "claim_pruner.py").read_text(encoding="utf-8")
        for needle in ("ev3", "ABRY", "Nemec", "barred_by_"):
            self.assertNotIn(needle, source)


class TestRuleGraphLoading(unittest.TestCase):
    def test_every_rule_cites_a_verified_pinned_holding(self) -> None:
        graph = load_rule_graph()
        self.assertEqual(len(graph.rules), 6)
        for rule in graph.rules:
            entry = graph.cases[rule.cited_precedent_id]
            self.assertEqual(entry["voice"], "holding")
            self.assertEqual(graph.pin_status[rule.cited_precedent_id], "verified")
            self.assertEqual(rule.review_status, "unreviewed")
        self.assertEqual(set(graph.pin_status.values()), {"verified"})
        self.assertEqual(len(graph.pin_status), 11)
        self.assertEqual(len(graph.graph_hash), 64)
        self.assertEqual(len(graph.holding_required_claim_types), 5)

    def test_integration_bar_cites_the_pinned_siga_holding_and_has_no_defeater(self) -> None:
        graph = load_rule_graph()
        rule = graph.rules_by_id["R3_INTEGRATION_BAR"]
        self.assertEqual(rule.cited_precedent_id, "siga-2013-h1-integrated-contract-bars-estoppel")
        self.assertEqual(rule.defeated_by, ())
        self.assertEqual({a["established_by"] for a in rule.applicability}, {"premise"})
        self.assertFalse(any(r.kind == "defeater" for r in graph.rules))

    def _load(self, mutate_rules=None, mutate_cases=None):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            kwargs = {}
            if mutate_rules is not None:
                doc = _read("rules/LEGAL_RULES.json")
                mutate_rules(doc)
                kwargs["rules_path"] = tmp_path / "rules.json"
                kwargs["rules_path"].write_text(json.dumps(doc), encoding="utf-8")
            if mutate_cases is not None:
                doc = _read("cases/CASES.json")
                mutate_cases(doc)
                kwargs["cases_path"] = tmp_path / "cases.json"
                kwargs["cases_path"].write_text(json.dumps(doc), encoding="utf-8")
            return load_rule_graph(**kwargs)

    def test_loading_fails_closed_on_bad_rules(self) -> None:
        def cite_unknown(doc):
            doc["rules"][0]["cited_precedent_id"] = "ev3-not-in-corpus"

        def cite_dissent(doc):
            doc["rules"][1]["cited_precedent_id"] = "nemec-2010-x1-jacobs-dissent"

        def cite_reserved(doc):
            doc["rules"][4]["cited_precedent_id"] = "hexion-2008-r1-industry-carveout-reserved"

        def bad_defeater(doc):
            doc["rules"][2]["defeated_by"] = ["R1_ANTI_RELIANCE_BAR"]

        def bad_condition(doc):
            doc["holding_bar_policy"]["cause_repurchase_forfeiture"]["overcome_when"] = ["vibes"]

        def no_holding_list(doc):
            del doc["claim_types_requiring_controlling_holding"]

        for mutate in (cite_unknown, cite_dissent, cite_reserved, bad_defeater, bad_condition, no_holding_list):
            with self.assertRaises(ValueError, msg=mutate.__name__):
                self._load(mutate_rules=mutate)

    def test_loading_fails_closed_on_unverifiable_citations(self) -> None:
        def invent_quote(doc):
            doc["entries"][0]["verbatim_quote"] = "Anti-reliance clauses always bar every claim of any kind whatsoever."

        def point_nowhere(doc):
            doc["entries"][0]["source_file"] = "cases/SOURCES/does_not_exist.json"

        def wrong_hash(doc):
            doc["entries"][0]["source_sha256"] = "0" * 64

        for mutate in (invent_quote, point_nowhere, wrong_hash):
            with self.assertRaises(ValueError, msg=mutate.__name__):
                self._load(mutate_cases=mutate)

    def test_graph_hash_changes_with_rules(self) -> None:
        def edit(doc):
            doc["rules"][0]["rationale"] += " (edited)"

        self.assertNotEqual(self._load(mutate_rules=edit).graph_hash, load_rule_graph().graph_hash)

    def test_tampered_quote_or_file_fails_the_pin(self) -> None:
        entry = copy.deepcopy(_read("cases/CASES.json")["entries"][0])
        self.assertEqual(verify_precedent_pin(entry), "verified")
        wrong_quote = dict(entry, verbatim_quote=entry["verbatim_quote"].replace("anti-reliance", "pro-reliance"))
        self.assertEqual(verify_precedent_pin(wrong_quote), "failed")
        self.assertEqual(verify_precedent_pin(dict(entry, source_sha256="0" * 64)), "failed")
        # A majority quote must not verify as a dissent, and the dissent must not verify as a holding.
        self.assertEqual(verify_precedent_pin(dict(entry, voice="dissent")), "failed")
        nemec_dissent = next(e for e in _read("cases/CASES.json")["entries"] if e["voice"] == "dissent")
        self.assertEqual(verify_precedent_pin(nemec_dissent), "verified")
        self.assertEqual(verify_precedent_pin(dict(nemec_dissent, voice="holding")), "failed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / entry["source_file"]
            target.parent.mkdir(parents=True)
            shutil.copy(ROOT / entry["source_file"], target)
            target.write_bytes(target.read_bytes() + b" ")
            self.assertEqual(verify_precedent_pin(entry, root), "failed")
            self.assertEqual(verify_precedent_pin(dict(entry, source_file="cases/SOURCES/nope.json"), root), "source_missing")

    def test_pdf_sidecar_must_match_its_recorded_hash(self) -> None:
        kuratle = next(e for e in _read("cases/CASES.json")["entries"] if e["entry_id"] == "kuratle-2013-h1-notice-and-cure")
        self.assertEqual(verify_precedent_pin(kuratle), "verified")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / "cases" / "SOURCES", root / "cases" / "SOURCES")
            self.assertEqual(verify_precedent_pin(kuratle, root), "verified")
            sidecar = root / (kuratle["source_file"] + ".txt")
            invented = "The court held that every termination for cause is void."
            sidecar.write_text(sidecar.read_text(encoding="utf-8") + "\n" + invented, encoding="utf-8")
            self.assertEqual(verify_precedent_pin(dict(kuratle, verbatim_quote=invented), root), "failed")
            self.assertEqual(verify_precedent_pin(kuratle, root), "failed")  # the altered sidecar is rejected outright
            (root / "cases" / "SOURCES" / "MANIFEST.json").unlink()
            self.assertEqual(verify_precedent_pin(kuratle, root), "source_missing")

    def test_authority_file_cannot_give_weight_to_a_non_holding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = _read("cases/AUTHORITY.json")
            doc["entries"]["nemec-2010-x1-jacobs-dissent"]["precedential_weight"] = "controlling_in_delaware_courts"
            path = Path(tmp) / "authority.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_rule_graph(authority_path=path)

    def test_authority_weight_depends_on_voice_as_well_as_court(self) -> None:
        authority = load_rule_graph().authority
        self.assertEqual(authority["nemec-2010-h1-express-right"]["precedential_weight"], "controlling_in_delaware_courts")
        self.assertEqual(authority["nemec-2010-x1-jacobs-dissent"]["precedential_weight"], "none_not_a_holding")
        self.assertEqual(authority["central-2011-r1-notice-condition-reserved"]["precedential_weight"], "none_not_a_holding")
        self.assertEqual(authority["abry-2006-d1-self-investigation"]["precedential_weight"], "none_not_a_holding")
        self.assertEqual(authority["abry-2006-h1-anti-reliance"]["precedential_weight"], "persuasive")
        self.assertEqual({a["subsequent_treatment"]["status"] for a in authority.values()}, {"unverified"})


ANTI_RELIANCE = dict(
    cited=["abry-2006-h1-anti-reliance"],
    premises=[("explicit_anti_reliance_clause", "stipulated"),
              ("claim_rests_on_statement_outside_four_corners", "stipulated")],
)
SIGA_ELEMENTS = ("fully_integrated_enforceable_contract", "contract_governs_the_promise_at_issue")


def promise_claim(premises=()) -> TypedClaim:
    return make_claim("pre_signing_term_sheet_promise",
                      cited=["siga-2013-h1-integrated-contract-bars-estoppel"], premises=list(premises))


class TestGraphView(unittest.TestCase):
    def test_anti_reliance_bar_is_barred_with_a_sourced_derivation(self) -> None:
        claim = make_claim("extra_contractual_fraud", **ANTI_RELIANCE)
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX)
        self.assertEqual(ge.status, BARRED)
        self.assertFalse(ge.compat.admitted)
        bars = [s for s in ge.derivation if s["effect"] == "bars"]
        self.assertTrue(bars)
        for step in bars:
            self.assertEqual(step["source"]["pin_status"], "verified")
            self.assertEqual(step["source"]["voice"], "holding")
        self.assertEqual(replay_graph_evaluation(ge, claim, CLAUSE, CTX, INDEX), [])

    def test_integration_clause_alone_leaves_the_siga_bar_open(self) -> None:
        # Both pinned conditions are missing from the record.
        bare = make_claim("pre_signing_term_sheet_promise", cited=["siga-2013-h1-integrated-contract-bars-estoppel"],
                          required=["promise_made"], premises=[("promise_made", "stipulated")])
        self.assertFalse(claim_pruner.evaluate_claim(bare, CLAUSE, CTX, INDEX).admitted)  # compat unchanged
        ge = evaluate_claim_graph(bare, CLAUSE, CTX, INDEX)
        bar_step = next(s for s in ge.derivation if s.get("rule_id") == "R3_INTEGRATION_BAR")
        self.assertEqual(bar_step["effect"], "open")
        self.assertEqual({(q["id"], q["state"]) for q in bar_step["questions"]},
                         {(e, "not_in_record") for e in SIGA_ELEMENTS})

    def test_siga_bar_applies_once_both_conditions_are_established(self) -> None:
        established = [(e, "stipulated") for e in SIGA_ELEMENTS]
        self.assertEqual(evaluate_claim_graph(promise_claim(established), CLAUSE, CTX, INDEX).status, BARRED)
        # An agreement to negotiate in good faith that sits in the integrated contract does not lift
        # the bar: the contract governs the promise, so the remedy is a contract claim, not estoppel.
        with_good_faith = promise_claim(established + [
            ("express_binding_agreement_to_negotiate_in_good_faith", "verified_exhibit"),
            ("term_sheet_incorporated_by_reference", "stipulated"),
        ])
        self.assertEqual(evaluate_claim_graph(with_good_faith, CLAUSE, CTX, INDEX).status, BARRED)

    def test_bar_condition_resolution_table(self) -> None:
        """Every combination of what the claimant and the respondent say about one condition."""
        yes = ("verified_exhibit", "stipulated")
        for c in yes:
            for r in yes + (None, "disputed", "missing"):
                self.assertEqual(resolve_bar_condition(c, r)[0], "established", (c, r))  # claimant concedes
            self.assertEqual(resolve_bar_condition(c, "false"), ("open", "contested"))
        for c in (None, "false", "disputed", "missing"):
            self.assertEqual(resolve_bar_condition(c, "false")[0], "refuted", c)  # respondent itself denies
        for r in yes:
            self.assertEqual(resolve_bar_condition(None, r), ("open", "asserted_by_respondent_only"))
            self.assertEqual(resolve_bar_condition("false", r), ("open", "contested"))
            self.assertEqual(resolve_bar_condition("disputed", r), ("open", "contested"))
        self.assertEqual(resolve_bar_condition(None, None), ("open", "not_in_record"))
        self.assertEqual(resolve_bar_condition("false", None), ("open", "denied_by_claimant"))
        self.assertEqual(resolve_bar_condition("disputed", None), ("open", "disputed"))
        self.assertEqual(resolve_bar_condition(None, "disputed"), ("open", "disputed"))
        self.assertEqual(resolve_bar_condition("missing", None), ("open", "not_established"))

    def _siga_step(self, ge):
        return next(s for s in ge.derivation if s.get("rule_id") == "R3_INTEGRATION_BAR")

    def test_one_sides_assertion_never_settles_a_bar_condition(self) -> None:
        integrated = [("fully_integrated_enforceable_contract", "stipulated")]
        governs = "contract_governs_the_promise_at_issue"

        # Respondent asserts the condition, claimant silent: open, not barred.
        ge = evaluate_claim_graph(promise_claim(integrated), CLAUSE, CTX, INDEX, bar_facts={governs: "stipulated"})
        self.assertEqual(self._siga_step(ge)["effect"], "open")
        self.assertIn({"kind": "bar_applicability", "id": governs, "rule_id": "R3_INTEGRATION_BAR",
                       "state": "asserted_by_respondent_only"}, ge.open_questions)

        # Claimant denies it through bar_replies: open, and the denial does not sink the claim.
        claim = make_claim("pre_signing_term_sheet_promise", cited=["siga-2013-h2-term-sheet-good-faith"],
                           premises=[("express_binding_agreement_to_negotiate_in_good_faith", "stipulated"),
                                     ("term_sheet_incorporated_by_reference", "stipulated")])
        facts = {"fully_integrated_enforceable_contract": "stipulated", governs: "verified_exhibit"}
        replies = {"fully_integrated_enforceable_contract": "stipulated", governs: "false"}
        denied = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX, bar_facts=facts, bar_replies=replies)
        self.assertEqual(denied.status, OPEN)
        self.assertEqual(self._siga_step(denied)["effect"], "open")
        self.assertEqual([(q["id"], q["state"]) for q in denied.open_questions], [(governs, "contested")])
        self.assertFalse(any(s["effect"] in ("bars", "unsupported") for s in denied.derivation))
        self.assertEqual(replay_graph_evaluation(denied, claim, CLAUSE, CTX, INDEX, bar_facts=facts, bar_replies=replies), [])
        self.assertTrue(replay_graph_evaluation(denied, claim, CLAUSE, CTX, INDEX, bar_facts=facts))
        # If the claimant concedes in reply, the bar applies.
        conceding = dict(replies, **{governs: "stipulated"})
        self.assertEqual(evaluate_claim_graph(claim, CLAUSE, CTX, INDEX, bar_facts=facts, bar_replies=conceding).status, BARRED)

        # The respondent itself concedes the promise is outside the contract: the bar does not apply.
        conceded = evaluate_claim_graph(promise_claim(integrated), CLAUSE, CTX, INDEX, bar_facts={governs: "false"})
        step = self._siga_step(conceded)
        self.assertEqual(step["effect"], "none")
        self.assertIn("denied_by_respondent", step["detail"])

        # The claimant concedes both conditions: the bar applies.
        both = promise_claim(integrated + [(governs, "stipulated")])
        self.assertEqual(self._siga_step(evaluate_claim_graph(both, CLAUSE, CTX, INDEX))["effect"], "bars")

    def test_bar_applies_on_its_conditions_even_if_the_packet_lacks_the_contract_term(self) -> None:
        no_flag = replace(CLAUSE, has_integration_clause=False)
        conceded = promise_claim([(e, "stipulated") for e in SIGA_ELEMENTS])
        ge = evaluate_claim_graph(conceded, no_flag, CTX, INDEX)
        self.assertEqual(ge.status, BARRED)
        step = self._siga_step(ge)
        self.assertNotIn("legacy_tag", step)  # the compat view knows nothing of it
        self.assertTrue(ge.compat.admitted)   # documented divergence: compat keys on the packet flag
        self.assertEqual(replay_graph_evaluation(ge, conceded, no_flag, CTX, INDEX), [])
        # With nothing said about the conditions and no contract term, the bar is not in play.
        silent = make_claim("pre_signing_term_sheet_promise", cited=["siga-2013-h2-term-sheet-good-faith"],
                            premises=[("express_binding_agreement_to_negotiate_in_good_faith", "stipulated"),
                                      ("term_sheet_incorporated_by_reference", "stipulated")])
        self.assertFalse(any(s.get("rule_id") == "R3_INTEGRATION_BAR"
                             for s in evaluate_claim_graph(silent, no_flag, CTX, INDEX).derivation))
        # An express-right bar needs the express right: no flag, no bar, whatever is said.
        no_right = replace(CLAUSE, express_repurchase_call_right=False)
        implied = make_claim("implied_covenant_override_express_right", cited=["nemec-2010-h1-express-right"],
                             premises=[("express_contractual_right_exercised_per_terms", "stipulated")])
        self.assertEqual(evaluate_claim_graph(implied, no_right, CTX, INDEX).status, STANDING)
        self.assertEqual(evaluate_claim_graph(implied, CLAUSE, CTX, INDEX).status, BARRED)

    def test_defeater_mechanism_with_a_synthetic_rule(self) -> None:
        """No rule in the shipped graph is a defeater. The mechanism is exercised with a made-up one
        (it cites a real holding only so that loading succeeds; it states no real doctrine)."""
        with tempfile.TemporaryDirectory() as tmp:
            doc = _read("rules/LEGAL_RULES.json")
            doc["rules"].append({
                "rule_id": "T_SYNTHETIC_DEFEATER", "kind": "defeater",
                "target_claim_type": "pre_signing_term_sheet_promise",
                "cited_precedent_id": "siga-2013-h2-term-sheet-good-faith",
                "when_elements_established": ["synthetic_condition"], "rationale": "test only",
            })
            next(r for r in doc["rules"] if r["rule_id"] == "R3_INTEGRATION_BAR")["defeated_by"] = ["T_SYNTHETIC_DEFEATER"]
            path = Path(tmp) / "rules.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            graph = load_rule_graph(rules_path=path)
        base = [(e, "stipulated") for e in SIGA_ELEMENTS]

        def bar_effect(extra):
            ge = evaluate_claim_graph(promise_claim(base + extra), CLAUSE, CTX, INDEX, graph=graph)
            return next(s for s in ge.derivation if s.get("rule_id") == "R3_INTEGRATION_BAR")

        self.assertEqual(bar_effect([])["effect"], "bars")
        self.assertEqual(bar_effect([("synthetic_condition", "false")])["effect"], "bars")
        lifted = bar_effect([("synthetic_condition", "verified_exhibit")])
        self.assertEqual(lifted["effect"], "none")
        self.assertIn("defeated by T_SYNTHETIC_DEFEATER", lifted["detail"])
        contested = bar_effect([("synthetic_condition", "disputed")])
        self.assertEqual(contested["effect"], "open")
        self.assertEqual(contested["questions"][0]["kind"], "defeater")

    def test_dissent_only_and_missing_element_claims_are_unsupported_not_barred(self) -> None:
        clause = replace(CLAUSE, express_repurchase_call_right=False)
        dissent_only = make_claim("implied_covenant_override_express_right",
                                  cited=["nemec-2010-x1-jacobs-dissent"],
                                  premises=[("arbitrary_timing", "stipulated")], required=["arbitrary_timing"])
        ge = evaluate_claim_graph(dissent_only, clause, CTX, INDEX)
        self.assertEqual(ge.status, UNSUPPORTED)
        self.assertIn("nemec-2010-x1-jacobs-dissent:dissent", ge.compat.rejected_non_holding_citations)

        missing = make_claim("wrongful_termination_acceleration", required=["terminated_without_cause"])
        self.assertEqual(evaluate_claim_graph(missing, CLAUSE, CTX, INDEX).status, UNSUPPORTED)

    def test_disputed_fact_is_open_and_carries_no_probability(self) -> None:
        claim = make_claim("wrongful_termination_acceleration", required=["terminated_without_cause"],
                           premises=[("terminated_without_cause", "disputed")], unvested=20_000)
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX)
        self.assertEqual(ge.status, OPEN)
        self.assertEqual(ge.open_questions, [{"kind": "fact", "id": "terminated_without_cause", "state": "disputed"}])
        self.assertTrue(ge.compat.admitted)  # compat view still prices it with the typed-in number
        graph_view = json.dumps({"status": ge.status, "open": ge.open_questions, "steps": ge.derivation})
        self.assertNotIn("bps", graph_view)

        settled = make_claim("wrongful_termination_acceleration", required=["terminated_without_cause"],
                             premises=[("terminated_without_cause", "stipulated")], unvested=20_000)
        ge2 = evaluate_claim_graph(settled, CLAUSE, CTX, INDEX)
        self.assertEqual(ge2.status, STANDING)
        self.assertEqual(ge2.coverage["level"], "contract_terms_only")

    def test_contract_term_bars_are_reported_as_such(self) -> None:
        ctx = replace(CTX, written_cure_notice_given=False)
        claim = make_claim("cause_repurchase_forfeiture", claimant="investor",
                           required=["performance_breach"], premises=[("performance_breach", "stipulated")],
                           vested=10_000)
        ge = evaluate_claim_graph(claim, CLAUSE, ctx, INDEX)
        self.assertEqual(ge.status, BARRED)
        terms = [s for s in ge.derivation if s["kind"] == "contract_term"]
        self.assertEqual(terms[0]["source"], {"type": "contract_term", "field": "cure_window_days", "value": 15})

    def test_notice_and_cure_rule_only_reaches_contracts_that_require_it(self) -> None:
        clause = replace(CLAUSE, cure_notice_required_for_cause=False)
        claim = make_claim("cause_repurchase_forfeiture", claimant="investor",
                           required=["performance_breach"], premises=[("performance_breach", "stipulated")],
                           vested=10_000)
        # The compat view refuses, as the old pruner did, for want of Kuratle's elements.
        self.assertFalse(claim_pruner.evaluate_claim(claim, clause, CTX, INDEX).admitted)
        ge = evaluate_claim_graph(claim, clause, CTX, INDEX)
        self.assertEqual(ge.status, STANDING)
        step = next(s for s in ge.derivation if s.get("rule_id") == "R7_NOTICE_AND_CURE")
        self.assertEqual(step["effect"], "none")
        self.assertIn("contract lacks cure_notice_required_for_cause", step["detail"])

    def test_notice_and_cure_is_decided_by_this_contracts_own_condition(self) -> None:
        claim = make_claim("cause_repurchase_forfeiture", claimant="investor",
                           required=["performance_breach"], premises=[("performance_breach", "stipulated")],
                           vested=10_000)
        # Notice given and 40 days afforded against a 15-day window: the condition is met, and the
        # claim is not required to recite the three steps listed in the Kuratle contract.
        met = replace(CTX, written_cure_notice_given=True, cure_days_afforded=40)
        ge = evaluate_claim_graph(claim, CLAUSE, met, INDEX)
        self.assertEqual(ge.status, STANDING)
        self.assertFalse(any(s["effect"] in ("bars", "unsupported") for s in ge.derivation))
        # No notice: barred, by the contract term and by the rule.
        unmet = replace(CTX, written_cure_notice_given=False)
        ge2 = evaluate_claim_graph(claim, CLAUSE, unmet, INDEX)
        self.assertEqual(ge2.status, BARRED)
        self.assertTrue(any(s["kind"] == "contract_term" and s["effect"] == "bars" for s in ge2.derivation))

    def test_mae_necessary_elements(self) -> None:
        hexion = INDEX["hexion-2008-h1-mae-durational"]
        premises = [(e, "stipulated") for e in hexion.required_elements]
        cited = make_claim("material_adverse_effect_excuse", cited=[hexion.entry_id], premises=premises)
        self.assertEqual(evaluate_claim_graph(cited, CLAUSE, CTX, INDEX).status, STANDING)
        # Elements shown, holding not cited: a defect in the submission, not a bar.
        uncited = make_claim("material_adverse_effect_excuse", cited=["nemec-2010-h1-express-right"],
                             premises=premises + [("express_contractual_right_exercised_per_terms", "stipulated")])
        ge = evaluate_claim_graph(uncited, CLAUSE, CTX, INDEX)
        self.assertEqual(ge.status, UNSUPPORTED)
        self.assertFalse(any(s["effect"] == "bars" for s in ge.derivation))
        # A factual element shown false: barred. One simply absent: not made out. One disputed: open.
        fact = premises[0][0]
        rest = premises[1:]
        shown_false = make_claim("material_adverse_effect_excuse", cited=[hexion.entry_id],
                                 premises=[(fact, "false")] + rest)
        self.assertEqual(evaluate_claim_graph(shown_false, CLAUSE, CTX, INDEX).status, BARRED)
        absent = make_claim("material_adverse_effect_excuse", cited=[hexion.entry_id], premises=rest)
        ge_absent = evaluate_claim_graph(absent, CLAUSE, CTX, INDEX)
        self.assertEqual(ge_absent.status, UNSUPPORTED)
        self.assertFalse(any(s["effect"] == "bars" for s in ge_absent.derivation))
        disputed = make_claim("material_adverse_effect_excuse", cited=[hexion.entry_id],
                              premises=[(fact, "disputed")] + rest)
        self.assertEqual(evaluate_claim_graph(disputed, CLAUSE, CTX, INDEX).status, OPEN)
        # Who bears the burden is not a fact to be shown: the rule itself does not ask for it.
        rule = load_rule_graph().rules_by_id["R6_MAE_DURATIONAL_THRESHOLD"]
        self.assertEqual(load_rule_graph().necessary_elements(rule), [p[0] for p in premises[:2]])
        self.assertNotIn("invoking_party_bears_burden", load_rule_graph().necessary_elements(rule))

    def test_graph_rules_apply_whatever_corpus_the_caller_supplies(self) -> None:
        hexion_id = "hexion-2008-h1-mae-durational"
        bare = make_claim("material_adverse_effect_excuse", cited=["nemec-2010-h1-express-right"],
                          premises=[("express_contractual_right_exercised_per_terms", "stipulated")])
        full = evaluate_claim_graph(bare, CLAUSE, CTX, INDEX)
        without = {k: v for k, v in INDEX.items() if k != hexion_id}
        ge = evaluate_claim_graph(bare, CLAUSE, CTX, without)
        self.assertEqual(full.status, UNSUPPORTED)
        self.assertEqual(ge.status, UNSUPPORTED)  # not STANDING just because Hexion was left out
        step = next(s for s in ge.derivation if s.get("rule_id") == "R6_MAE_DURATIONAL_THRESHOLD")
        self.assertEqual(step["kind"], "rule_necessary_elements")
        self.assertEqual(step["source"]["pin_status"], "verified")
        self.assertEqual(replay_graph_evaluation(ge, bare, CLAUSE, CTX, without), [])

        # An entry that reuses the pinned id but says something else is not the pinned holding.
        doctored = {**INDEX, hexion_id: replace(INDEX[hexion_id], required_elements=[])}
        ge2 = evaluate_claim_graph(bare, CLAUSE, CTX, doctored)
        self.assertEqual(ge2.status, UNSUPPORTED)
        doctored_steps = [s for s in ge2.derivation if s.get("precedent_id") == hexion_id and s["kind"] == "holding_bar"]
        for step in doctored_steps:
            self.assertEqual(step["source"]["pin_status"], "differs_from_corpus")
            self.assertNotIn("rule_id", step)
        for sentence in explain(ge2.analysis, load_rule_graph()):
            if "DIFFERS FROM PINNED CORPUS" in sentence["text"]:
                self.assertEqual(sentence["authority_check"], "unverified")
        self.assertEqual(replay_graph_evaluation(ge2, bare, CLAUSE, CTX, doctored), [])

        # Relabelling a pinned dissent as a holding does not make it one in the record.
        relabelled = {**INDEX, "nemec-2010-x1-jacobs-dissent": replace(INDEX["nemec-2010-x1-jacobs-dissent"], voice="holding", relation_strength="sufficient_on_case_facts")}
        claim = make_claim("wrongful_termination_acceleration", cited=["nemec-2010-x1-jacobs-dissent"],
                           required=["e"], premises=[("e", "stipulated")])
        ge3 = evaluate_claim_graph(claim, CLAUSE, CTX, relabelled)
        cite = next(s for s in ge3.derivation if s["kind"] == "citation")
        self.assertEqual(cite["source"]["pin_status"], "differs_from_corpus")
        self.assertEqual(replay_graph_evaluation(ge3, claim, CLAUSE, CTX, relabelled), [])

    def test_unknown_coverage_is_not_assessed_instead_of_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            coverage = _read("rules/COVERAGE.json")
            del coverage["claim_types"]["wrongful_termination_acceleration"]
            path = Path(tmp) / "coverage.json"
            path.write_text(json.dumps(coverage), encoding="utf-8")
            graph = load_rule_graph(coverage_path=path)
        claim = make_claim("wrongful_termination_acceleration", required=["terminated_without_cause"],
                           premises=[("terminated_without_cause", "stipulated")], unvested=20_000)
        self.assertEqual(evaluate_claim_graph(claim, CLAUSE, CTX, INDEX, graph=graph).status, NOT_ASSESSED)
        flag_level = evaluate_claim_against_rule_graph("wrongful_termination_acceleration", {}, graph=graph)
        self.assertEqual(flag_level["status"], NOT_ASSESSED)
        self.assertEqual(evaluate_claim_graph(claim, CLAUSE, CTX, INDEX).status, STANDING)

    def _stray(self) -> PrecedentEntry:
        return PrecedentEntry(
            entry_id="stray_holding", case_name="Stray v. Case", citation="1 A.3d 1", court="Del.",
            decision_date="2020-01-01", source_file="cases/SOURCES/none.json", source_url="https://example.invalid",
            source_sha256="a" * 64, verbatim_quote="A quotation that is long enough to pass validation.",
            voice="holding", relation_strength="bars_claim", doctrinal_topic="t",
            bars_claim_types=["wrongful_termination_acceleration"],
        )

    def test_holding_outside_the_rule_graph_is_flagged_and_never_verified(self) -> None:
        index = {**INDEX, "stray_holding": self._stray()}
        claim = make_claim("wrongful_termination_acceleration", required=["e"], premises=[("e", "stipulated")])
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, index)
        self.assertEqual(ge.status, BARRED)
        step = next(s for s in ge.derivation if s.get("precedent_id") == "stray_holding")
        self.assertIn("not linked to a rule in the rule graph", step["detail"])
        self.assertEqual(step["source"]["pin_status"], "not_in_corpus")
        sentence = next(s for s in explain(ge.analysis, load_rule_graph()) if "stray_holding" in s["text"])
        self.assertEqual(sentence["authority_check"], "unverified")
        # Under the authority policy an unpinned holding of unknown weight cannot keep a bar closed.
        strict = EvaluationPolicy(treat_persuasive_only_bars_as_open=True)
        ge2 = evaluate_claim_graph(claim, CLAUSE, CTX, index, policy=strict)
        self.assertEqual(ge2.status, OPEN)
        self.assertIn({"kind": "authority", "id": "stray_holding", "state": "weight_unknown"}, ge2.open_questions)

    def test_docket_level_graph_view_on_stored_scenarios(self) -> None:
        seen = set()
        for scenario in SCENARIOS:
            ctx = CapTableAndDisputeContext(**scenario["context"])
            claims = [typed_claim(c) for c in docket(scenario, "bluffed")["claims"]]
            for claim, ge in zip(claims, prune_claims_graph(claims, CLAUSE, ctx, ENTRIES)):
                seen.add(ge.status)
                self.assertEqual(replay_graph_evaluation(ge, claim, CLAUSE, ctx, INDEX), [])
                if ge.status in (BARRED, UNSUPPORTED):
                    self.assertFalse(ge.compat.admitted)
        self.assertTrue({BARRED, STANDING} <= seen)

    def test_views_agree_except_where_documented(self) -> None:
        """With the pinned corpus supplied, a claim the compat view admits is STANDING or OPEN in the
        graph view, except when the record itself establishes a bar whose contract term the packet
        does not record (the graph view applies it; the compat view cannot see it)."""
        rng = random.Random(7)
        holdings = [e for e in ENTRIES if e.voice == "holding"]
        elements = sorted({el for e in ENTRIES for el in e.required_elements})
        graph_only_bars = 0
        for i in range(3000):
            clause = replace(CLAUSE, has_explicit_anti_reliance_clause=rng.random() < 0.5,
                             has_integration_clause=rng.random() < 0.5,
                             express_repurchase_call_right=rng.random() < 0.5,
                             cure_notice_required_for_cause=rng.random() < 0.5)
            cited = [h.entry_id for h in rng.sample(holdings, rng.randint(0, 2))]
            needed = set(rng.sample(elements, rng.randint(0, 3)))
            for cid in cited:
                needed.update(INDEX[cid].required_elements)
            premises = [(el, rng.choice(["verified_exhibit", "stipulated", "disputed", "false"])) for el in sorted(needed)]
            claim = make_claim(rng.choice(sorted(VALID_CLAIM_TYPES)), cited=cited, premises=premises,
                               claimant=rng.choice(["founder", "investor"]), claim_id=f"p{i}")
            facts = {el: rng.choice(["stipulated", "false", "disputed"]) for el in rng.sample(elements, rng.randint(0, 2))}
            ge = evaluate_claim_graph(claim, clause, CTX, INDEX, bar_facts=facts)
            self.assertEqual(replay_graph_evaluation(ge, claim, clause, CTX, INDEX, bar_facts=facts), [])
            if ge.compat.admitted and ge.status not in (STANDING, OPEN):
                disposing = [s for s in ge.derivation if s["effect"] in ("bars", "unsupported")]
                self.assertTrue(disposing and all(s["kind"] == "rule_bar" and "legacy_tag" not in s for s in disposing),
                                f"undocumented divergence: {claim} -> {ge.status}")
                graph_only_bars += 1
            # A bar whose conditions the claimant concedes and the respondent does not deny always bars.
            for step in ge.derivation:
                if step["kind"] == "rule_bar" and step["effect"] == "none" and "legacy_tag" in step:
                    self.assertTrue("denied_by_respondent" in step["detail"] or "lacks" in step["detail"]
                                    or "defeated" in step["detail"], step)
        self.assertGreater(graph_only_bars, 0)


class TestPoliciesAndAttestations(unittest.TestCase):
    def test_persuasive_only_bar_can_be_reported_open(self) -> None:
        claim = make_claim("extra_contractual_fraud", **ANTI_RELIANCE)
        strict = EvaluationPolicy(treat_persuasive_only_bars_as_open=True)
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX, policy=strict)
        self.assertEqual(ge.status, OPEN)
        self.assertIn({"kind": "authority", "id": "abry-2006-h1-anti-reliance", "state": "persuasive_only"}, ge.open_questions)
        self.assertFalse(ge.compat.admitted)  # policies never change the compat view
        self.assertEqual(replay_graph_evaluation(ge, claim, CLAUSE, CTX, INDEX, policy=strict), [])
        self.assertTrue(replay_graph_evaluation(ge, claim, CLAUSE, CTX, INDEX))  # replayed under the wrong policy

    def test_attestation_rules(self) -> None:
        base = _read("cases/ATTESTATIONS.json")
        self.assertEqual(base["attestations"], [])
        entry = next(e for e in _read("cases/CASES.json")["entries"] if e["entry_id"] == "nemec-2010-h1-express-right")
        current = proposition_sha256(entry)

        def status_with(attestations) -> str:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "att.json"
                path.write_text(json.dumps({"attestations": attestations}), encoding="utf-8")
                return load_rule_graph(attestations_path=path).attestation_status("nemec-2010-h1-express-right")

        def att(attestor, kind, verdict="supports", sha=current):
            return {"entry_id": "nemec-2010-h1-express-right", "attestor": attestor, "attestor_kind": kind,
                    "verdict": verdict, "proposition_sha256": sha}

        self.assertEqual(status_with([]), "unattested")
        self.assertEqual(status_with([att("model-a", "model")]), "unattested")
        self.assertEqual(status_with([att("model-a", "model"), att("model-a", "model")]), "unattested")
        self.assertEqual(status_with([att("model-a", "model"), att("model-b", "model")]), "attested")
        self.assertEqual(status_with([att("j.doe", "lawyer")]), "attested")
        self.assertEqual(status_with([att("j.doe", "lawyer"), att("model-a", "model", "does_not_support")]), "disputed")
        # An attestation of an earlier wording of the proposition does not count.
        self.assertEqual(status_with([att("j.doe", "lawyer", sha="f" * 64)]), "unattested")
        self.assertNotEqual(proposition_sha256(dict(entry, relation_strength="necessary")), current)

    def test_unattested_interpretations_can_be_held_open(self) -> None:
        claim = make_claim("extra_contractual_fraud", **ANTI_RELIANCE)
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX,
                                  policy=EvaluationPolicy(require_attested_interpretations=True))
        self.assertEqual(ge.status, OPEN)
        self.assertTrue(any(q["kind"] == "attestation" for q in ge.open_questions))


class TestDerivationsAndExplanations(unittest.TestCase):
    def setUp(self) -> None:
        self.graph = load_rule_graph()
        self.claim = make_claim("extra_contractual_fraud", **ANTI_RELIANCE)
        self.ge = evaluate_claim_graph(self.claim, CLAUSE, CTX, INDEX)

    def _replay(self, analysis, graph=None):
        tampered = replace(self.ge, analysis=analysis)
        return replay_graph_evaluation(tampered, self.claim, CLAUSE, CTX, INDEX, graph=graph)

    def test_untouched_record_replays(self) -> None:
        self.assertEqual(self._replay(self.ge.analysis), [])
        self.assertEqual(check_derivation_consistency(self.ge.analysis, self.graph), [])

    def test_replay_detects_every_tampering_the_review_tried(self) -> None:
        def flipped_effects_and_status(a):
            for s in a.steps:
                if s["effect"] == "bars":
                    s["effect"] = "none"
            a.status = STANDING

        def fabricated_step_on_a_nonexistent_case(a):
            a.steps.append({"seq": len(a.steps), "kind": "holding_bar", "effect": "bars", "detail": "invented",
                            "precedent_id": "ghost-v-phantom",
                            "source": {"type": "precedent", "entry_id": "ghost-v-phantom", "case_name": "Ghost v. Phantom",
                                       "citation": "0 A.3d 0", "voice": "holding", "source_sha256": "b" * 64,
                                       "pin_status": "verified", "precedential_weight": "controlling_in_delaware_courts",
                                       "subsequent_treatment": "unverified", "interpretation": "attested"}})

        def preserve_rule_used_as_a_bar(a):
            step = next(s for s in a.steps if s.get("rule_id") == "R1_ANTI_RELIANCE_BAR")
            step["rule_id"] = "R4_INTENTIONAL_FRAUD_PRESERVED"
            step["precedent_id"] = "abry-2006-h2-intentional-contractual-fraud"
            step["source"] = self.graph.source_pin("abry-2006-h2-intentional-contractual-fraud")

        def dissent_smuggled_in_as_a_bar(a):
            a.steps.append({"seq": len(a.steps), "kind": "citation_rejected", "effect": "bars", "detail": "x",
                            "precedent_id": "nemec-2010-x1-jacobs-dissent",
                            "source": self.graph.source_pin("nemec-2010-x1-jacobs-dissent")})

        def doctored_source(a):
            step = next(s for s in a.steps if s["effect"] == "bars")
            step["source"] = dict(step["source"], verbatim_quote="Anti-reliance clauses bar everything.",
                                  interpretation="attested")

        def swapped_status_only(a):
            a.status = STANDING

        def dropped_step(a):
            a.steps = [s for s in a.steps if s["effect"] != "bars"]
            for i, s in enumerate(a.steps):
                s["seq"] = i
            a.compat_reasons = [s["legacy_tag"] for s in a.steps if s.get("legacy_tag")]
            a.status = STANDING

        for tamper in (flipped_effects_and_status, fabricated_step_on_a_nonexistent_case, preserve_rule_used_as_a_bar,
                       dissent_smuggled_in_as_a_bar, doctored_source, swapped_status_only, dropped_step):
            analysis = copy.deepcopy(self.ge.analysis)
            tamper(analysis)
            self.assertTrue(self._replay(analysis), f"replay accepted: {tamper.__name__}")

    def test_replay_detects_dropped_open_steps_and_questions(self) -> None:
        claim = make_claim("wrongful_termination_acceleration", required=["t"], premises=[("t", "disputed")])
        ge = evaluate_claim_graph(claim, CLAUSE, CTX, INDEX)
        self.assertEqual(ge.status, OPEN)

        no_questions = copy.deepcopy(ge.analysis)
        no_questions.open_questions = []
        self.assertTrue(replay_graph_evaluation(replace(ge, analysis=no_questions), claim, CLAUSE, CTX, INDEX))

        no_open_step = copy.deepcopy(ge.analysis)
        no_open_step.steps = [s for s in no_open_step.steps if s["effect"] != "open"]
        no_open_step.open_questions = []
        no_open_step.status = STANDING
        self.assertEqual(check_derivation_consistency(no_open_step, self.graph), [])  # internally consistent...
        self.assertTrue(replay_graph_evaluation(replace(ge, analysis=no_open_step), claim, CLAUSE, CTX, INDEX))  # ...but not what the inputs give

    def test_replay_detects_tampering_with_the_outer_record(self) -> None:
        admitted = make_claim("wrongful_termination_acceleration", required=["t"], premises=[("t", "stipulated")])
        clean = evaluate_claim_graph(admitted, CLAUSE, CTX, INDEX)
        self.assertEqual(clean.status, STANDING)
        for forged in (
            replace(self.ge, status=STANDING),
            replace(self.ge, derivation=[]),
            replace(self.ge, open_questions=[{"kind": "fact", "id": "x", "state": "disputed"}]),
            replace(self.ge, compat=clean.compat),
            replace(self.ge, status=STANDING, derivation=clean.derivation, compat=clean.compat),
            replace(self.ge, coverage={"level": "none", "rule_ids": []}),
            replace(self.ge, graph_hash="0" * 64),
        ):
            self.assertTrue(replay_graph_evaluation(forged, self.claim, CLAUSE, CTX, INDEX))

    def test_replay_does_not_trust_the_records_own_equality(self) -> None:
        class AlwaysEqualStr(str):
            def __eq__(self, other):  # noqa: D401
                return True

            def __ne__(self, other):
                return False

            __hash__ = str.__hash__

        class AlwaysEqualList(list):
            def __eq__(self, other):
                return True

            def __ne__(self, other):
                return False

        admitted = make_claim("wrongful_termination_acceleration", required=["t"], premises=[("t", "stipulated")])
        clean = evaluate_claim_graph(admitted, CLAUSE, CTX, INDEX)
        forged = replace(self.ge, status=AlwaysEqualStr("STANDING"), derivation=AlwaysEqualList([]),
                         open_questions=AlwaysEqualList([]), compat=clean.compat)
        self.assertTrue(replay_graph_evaluation(forged, self.claim, CLAUSE, CTX, INDEX))
        # A value that merely compares equal (False for 0) is not the recorded value either.
        swapped = replace(self.ge, compat=replace(self.ge.compat, effective_prob_bps=False))
        self.assertTrue(replay_graph_evaluation(swapped, self.claim, CLAUSE, CTX, INDEX))

    def test_badly_malformed_records_fail_replay_without_raising(self) -> None:
        for mutate in (
            lambda a: setattr(a, "steps", None),
            lambda a: a.steps[0].__setitem__("questions", 5),
            lambda a: a.steps[0].__setitem__("source", "a string"),
            lambda a: a.steps[0].__setitem__("rule_id", ["R1_ANTI_RELIANCE_BAR"]),
            lambda a: a.steps[0].__setitem__("precedent_id", ["x"]),
        ):
            broken = copy.deepcopy(self.ge.analysis)
            mutate(broken)
            self.assertTrue(self._replay(broken))
        self.assertTrue(replay_graph_evaluation(replace(self.ge, analysis=None), self.claim, CLAUSE, CTX, INDEX))  # type: ignore[arg-type]

    def test_malformed_steps_are_reported_not_raised(self) -> None:
        broken = copy.deepcopy(self.ge.analysis)
        del broken.steps[0]["effect"]
        broken.steps.append("not a step")  # type: ignore[arg-type]
        self.assertTrue(check_derivation_consistency(broken, self.graph))
        self.assertTrue(self._replay(broken))
        self.assertTrue(explain(copy.deepcopy(self.ge.analysis), self.graph))

    def test_replay_detects_a_changed_graph_or_changed_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = _read("rules/LEGAL_RULES.json")
            doc["rules"][0]["rationale"] += " (edited)"
            path = Path(tmp) / "rules.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            other = load_rule_graph(rules_path=path)
        self.assertTrue(any("different version" in p for p in self._replay(self.ge.analysis, graph=other)))
        no_clause = replace(CLAUSE, has_explicit_anti_reliance_clause=False)
        self.assertTrue(replay_graph_evaluation(self.ge, self.claim, no_clause, CTX, INDEX))
        # Inputs that would give the very same output are still not the inputs of this record.
        same_output_clause = replace(CLAUSE, calderbank_zopa_buffer_bps=CLAUSE.calderbank_zopa_buffer_bps + 1)
        same_output_claim = replace(self.claim, merits_win_prob_bps=self.claim.merits_win_prob_bps + 1)
        self.assertEqual(evaluate_claim_graph(self.claim, same_output_clause, CTX, INDEX).derivation, self.ge.derivation)
        for clause, claim in ((same_output_clause, self.claim), (CLAUSE, same_output_claim)):
            problems = replay_graph_evaluation(self.ge, claim, clause, CTX, INDEX)
            self.assertTrue(any("inputs hash" in p for p in problems))

    def test_explanation_says_what_is_and_is_not_verified(self) -> None:
        sentences = explain(self.ge.analysis, self.graph)
        for s in sentences:
            self.assertRegex(s["text"], r"\[[^\]]+\]$")
            self.assertIs(s["facts_pinned"], False)
            self.assertNotIn("verified", s)  # no bare "verified" flag to misread
        barred = [s for s in sentences if s["effect"] == "bars"]
        self.assertTrue(barred and all(s["authority_check"] == "verified" for s in barred))
        self.assertIn("interpretation:unattested", barred[0]["text"])
        self.assertIn("later treatment:unverified", barred[0]["text"])
        self.assertIn("weight:persuasive", barred[0]["text"])
        self.assertEqual(sentences[-1]["authority_check"], "derived")
        self.assertIn("contract terms and facts are not pinned", sentences[-1]["text"])

        ctx = replace(CTX, written_cure_notice_given=False)
        cause = make_claim("cause_repurchase_forfeiture", claimant="investor", required=["performance_breach"],
                           premises=[("performance_breach", "stipulated")], vested=10_000)
        cause_sentences = explain(evaluate_claim_graph(cause, CLAUSE, ctx, INDEX).analysis, self.graph)
        terms = [s for s in cause_sentences if "[contract term" in s["text"]]
        self.assertTrue(terms and all(s["authority_check"] == "unverified" for s in terms))
        self.assertIn("UNPINNED", terms[0]["text"])
        self.assertIn("rest on an unverified source", cause_sentences[-1]["text"])

        dissent = make_claim("implied_covenant_override_express_right", cited=["nemec-2010-x1-jacobs-dissent"],
                             required=["a"], premises=[("a", "stipulated")])
        rejected = next(s for s in explain(evaluate_claim_graph(dissent, CLAUSE, CTX, INDEX).analysis, self.graph)
                        if "dissent, not a majority holding" in s["text"])
        self.assertIn("weight:none_not_a_holding", rejected["text"])

    def test_pinned_fact_and_term_sentences_are_checked_against_their_documents(self) -> None:
        import hashlib

        rules = list(self.graph.rules)
        cases = self.graph.cases
        doc = "Section 12.7(E): On or after an Event of Default, Landlord gets 100% of Sublease Profits."
        sha = hashlib.sha256(doc.encode("utf-8")).hexdigest()
        quote = "Landlord gets 100% of Sublease Profits."
        term = PinnedContractTermNode("sublease_override", "Section 12.7(E)", sha, quote, doc.index(quote), "100%")
        fact = PinnedFactNode("F1", "prior default", "disputed", "E1", sha, quote, doc.index(quote))
        tree = {"branches": [{"branch_id": "BR_0", "world": {"F1": True}, "utility_a": 1, "utility_b": 2, "assignment": {}}]}
        barred = {"claim_type": "extra_contractual_fraud",
                  **evaluate_claim_against_rule_graph("extra_contractual_fraud", {"has_explicit_anti_reliance_clause": True})}
        no_rule = {"claim_type": "wrongful_termination_acceleration",
                   **evaluate_claim_against_rule_graph("wrongful_termination_acceleration", {})}

        unchecked = explanation_report([barred, no_rule], rules, cases, [term], [fact], tree)
        self.assertEqual([s["check"] for s in unchecked["sentences"]],
                         ["unverified", "unverified", "verified", "derived", "unverified"])
        self.assertIn("pin:unchecked", unchecked["sentences"][0]["text"])
        self.assertEqual((unchecked["unverified_count"], unchecked["derived_count"]), (3, 1))

        checked = explanation_report([barred, no_rule], rules, cases, [term], [fact], tree, sources={sha: doc})
        self.assertEqual([s["check"] for s in checked["sentences"]],
                         ["verified", "verified", "verified", "derived", "unverified"])
        self.assertIn("pin:verified", checked["sentences"][0]["text"])

        moved = replace(term, quote_char_offset=term.quote_char_offset + 1)
        failed = explanation_report([barred], rules, cases, [moved], [], {"branches": []}, sources={sha: doc})
        self.assertIn("pin:FAILED", failed["sentences"][0]["text"])
        self.assertEqual(failed["unverified_count"], 1)


if __name__ == "__main__":
    unittest.main()
