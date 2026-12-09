"""FrameGraph: pinned facts and contract terms, conditional settlement trees, and explanations.

The legal rule graph itself (rules, defeat links, coverage, authority, attestations, derivations)
lives in `mechanism/rule_graph.py` and is what `mechanism/claim_pruner.py` evaluates every claim
through. This module adds the pieces that sit around it:

  * `PinnedFactNode` / `PinnedContractTermNode`: a fact or contract term tied to a document hash,
    an exact quote and its offset, checked with `verify_pinned_text`.
  * `solve_conditional_frame_graph`: one settlement branch per combination of disputed facts
    ("if F is true -> X; if F is false -> Y") instead of a typed-in win probability.
  * `explanation_report` / `render_grounded_explanation`: sentences generated only from graph
    nodes. Each sentence says whether its pin was actually checked against the source text.
"""
from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from mechanism.deal_graph import DealGraph, solve_deal_graph, verify_batch_in_lean
from mechanism.rule_graph import (
    BARRED,
    CASES_PATH,
    NOT_ASSESSED,
    OPEN,
    RULES_PATH,
    STANDING,
    EvaluationPolicy,
    Rule,
    RuleGraph,
    _bar_effect,
    load_rule_graph,
)

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class PinnedFactNode:
    fact_id: str
    description: str
    status: str  # "stipulated_true" | "stipulated_false" | "disputed"
    exhibit_id: str
    exhibit_sha256: str
    verbatim_quote: str
    quote_char_offset: int


@dataclass(frozen=True)
class PinnedContractTermNode:
    term_id: str
    section_citation: str
    doc_sha256: str
    verbatim_quote: str
    quote_char_offset: int
    value: Any
    cross_model_agreed: bool = True


# A legal rule node is a rule of the rule graph.
LegalRuleNode = Rule


def verify_pinned_text(source_text: str, expected_sha256: str, verbatim_quote: str, offset: int) -> bool:
    """Verify source document SHA-256 and exact verbatim quote presence at the recorded offset."""
    if hashlib.sha256(source_text.encode("utf-8")).hexdigest() != expected_sha256:
        return False
    if not verbatim_quote:
        return offset == -1
    return offset >= 0 and source_text[offset : offset + len(verbatim_quote)] == verbatim_quote


def load_verified_rule_graph(
    rules_path: Path = RULES_PATH,
    cases_path: Path = CASES_PATH,
) -> tuple[list[Rule], dict[str, dict[str, Any]]]:
    """Load the rule graph and return (rules, precedent index). Loading fails closed if any rule
    cites an unknown entry, a non-holding, or an entry whose hash or quote does not verify."""
    graph = load_rule_graph(rules_path=rules_path, cases_path=cases_path)
    return list(graph.rules), dict(graph.cases)


class _ContractFlags:
    """Read-only view of contract flags for flag-level evaluation (missing flags are False)."""

    def __init__(self, flags: dict[str, bool]) -> None:
        self._flags = dict(flags)

    def __getattr__(self, name: str) -> bool:
        return bool(self._flags.get(name, False))


def evaluate_claim_against_rule_graph(
    claim_type: str,
    contract_flags: dict[str, bool],
    rules: list[Rule] | None = None,
    premise_status: dict[str, str] | None = None,
    graph: RuleGraph | None = None,
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Flag-level check of a claim type against the declared bars, without a full claim tree.

    `premise_status` is the claimant's position on each condition and `bar_facts` the responding
    party's. Returns BARRED when a bar's conditions are established, OPEN when a condition or a
    defeater is unresolved, STANDING when no encoded bar is in play, and NOT_ASSESSED when the
    graph has no coverage for the claim type. For a full evaluation with
    citations, elements and premises use `mechanism.claim_pruner.evaluate_claim_graph`.
    """
    graph = graph or load_rule_graph()
    rules = list(rules) if rules is not None else list(graph.rules)
    flags = _ContractFlags(contract_flags)
    statuses = dict(premise_status or {})
    applied: list[str] = []
    questions: list[dict[str, Any]] = []
    effects: list[str] = []
    for rule in rules:
        if rule.kind != "bar" or rule.target_claim_type != claim_type:
            continue
        effect, qs, _detail, addressed = _bar_effect(
            rule, flags, statuses, dict(bar_facts or {}), {}, graph, policy or EvaluationPolicy()
        )
        flag_on = getattr(flags, str(rule.trigger_contract_flag))
        if not flag_on and not (effect == "bars" or (effect == "open" and addressed)):
            continue
        applied.append(rule.rule_id)
        effects.append(effect)
        questions.extend(q for q in qs if q not in questions)
    coverage = graph.coverage_for(claim_type)
    if "bars" in effects:
        status = BARRED
    elif coverage["level"] == "none":
        status = NOT_ASSESSED
    elif "open" in effects:
        status = OPEN
    else:
        status = STANDING
    return {"status": status, "applied_rules": applied, "open_questions": questions, "coverage": coverage}


def solve_conditional_frame_graph(
    disputed_facts: list[PinnedFactNode],
    build_deal_graph_for_world: Callable[[dict[str, bool]], DealGraph],
    verify_in_lean: bool = True,
) -> dict[str, Any]:
    """Solve and formally certify a conditional settlement tree over all 2^k disputed-fact worlds.

    Eliminates arbitrary typed-in win probabilities and magic adverse-inference shifts:
    every factual branch gets its own exact Nash-optimal DealGraph package certified in Lean 4.36.0.
    """
    active_disputed = [f for f in disputed_facts if f.status == "disputed"]
    fixed_facts = {
        f.fact_id: (f.status == "stipulated_true")
        for f in disputed_facts
        if f.status in ("stipulated_true", "stipulated_false")
    }

    branches: list[dict[str, Any]] = []
    lean_batch: list[tuple[str, DealGraph, dict[str, int]]] = []

    for idx, combo in enumerate(itertools.product((False, True), repeat=len(active_disputed))):
        world = dict(fixed_facts)
        for fnode, val in zip(active_disputed, combo):
            world[fnode.fact_id] = val
        dg = build_deal_graph_for_world(world)
        opt = solve_deal_graph(dg)
        tag = f"BR_{idx}"
        lean_batch.append((tag, dg, opt["assignment"]))
        branches.append(
            {
                "branch_id": tag,
                "world": world,
                "deal_id": dg.deal_id,
                "assignment": opt["assignment"],
                "utility_a": opt["utility_a"],
                "utility_b": opt["utility_b"],
                "joint_welfare": opt["joint_welfare"],
                "nash_product": opt["nash_product"],
            }
        )

    if verify_in_lean and lean_batch:
        lean_res = verify_batch_in_lean(lean_batch)
        for br in branches:
            lr = lean_res[br["branch_id"]]
            assert lr["certified"] and lr["zero_axioms"], f"Lean failed on conditional branch {br['branch_id']}: {lr}"
            br["lean_certified"] = True
            br["lean_zero_axioms"] = True

    # Quantify the Value-of-Information / cash swing across factual branches
    cash_vals = []
    for br in branches:
        # First lever is conventionally the cash transfer; fall back to utility_a if needed
        cash_vals.append(br["utility_a"])
    utility_a_swing = (max(cash_vals) - min(cash_vals)) if cash_vals else 0

    return {
        "disputed_fact_ids": [f.fact_id for f in active_disputed],
        "n_branches": len(branches),
        "all_branches_lean_certified": all(b.get("lean_certified", False) for b in branches),
        "party_a_utility_swing": utility_a_swing,
        "branches": branches,
    }


def explanation_report(
    claim_evaluations: list[dict[str, Any]],
    rules: list[Rule],
    case_index: dict[str, dict[str, Any]],
    contract_terms: list[PinnedContractTermNode],
    facts: list[PinnedFactNode],
    conditional_tree: dict[str, Any],
    sources: dict[str, str] | None = None,
    graph: RuleGraph | None = None,
) -> dict[str, Any]:
    """Graph-only explanation with an honest account of what was checked.

    Each sentence carries a `check`: 'verified', 'unverified' or 'derived'. `sources` maps a
    document SHA-256 to its text. A contract-term or fact sentence is 'verified' only when its
    document is supplied and the quote sits at the recorded offset; with no document it reads
    `pin:unchecked`, with a mismatch `pin:FAILED`, and either way it is 'unverified'. A rule
    sentence is 'verified' only when every cited holding's saved opinion hashes correctly and
    contains the quote. A sentence that cites no external source (no encoded bar triggered) is
    'derived'. A branch sentence is 'verified' only when Lean certified that branch.
    """
    graph = graph or load_rule_graph()
    sources = sources or {}
    rule_map = {r.rule_id: r for r in rules}
    sentences: list[dict[str, Any]] = []

    def pin_state(sha: str, quote: str, offset: int) -> str:
        text = sources.get(sha)
        if text is None:
            return "unchecked"
        return "verified" if verify_pinned_text(text, sha, quote, offset) else "FAILED"

    for term in contract_terms:
        state = pin_state(term.doc_sha256, term.verbatim_quote, term.quote_char_offset)
        agree_tag = "cross-model-agreed" if term.cross_model_agreed else "flagged-for-gc-review"
        sentences.append({
            "text": (
                f"Contract term '{term.term_id}' is fixed at {term.value!r} ({agree_tag}) "
                f"[Contract {term.section_citation} | sha256:{term.doc_sha256[:12]} | "
                f"offset:{term.quote_char_offset} | pin:{state}]."
            ),
            "check": "verified" if state == "verified" else "unverified",
        })

    for f in facts:
        state = pin_state(f.exhibit_sha256, f.verbatim_quote, f.quote_char_offset)
        sentences.append({
            "text": (
                f"Factual premise '{f.fact_id}' ({f.description}) has status '{f.status}' "
                f"[Exhibit {f.exhibit_id} | sha256:{f.exhibit_sha256[:12]} | "
                f"offset:{f.quote_char_offset} | pin:{state}]."
            ),
            "check": "verified" if state == "verified" else "unverified",
        })

    for ev in claim_evaluations:
        verified = True
        check = "derived"
        if ev["applied_rules"]:
            cites = []
            for rid in ev["applied_rules"]:
                r = rule_map[rid]
                c = case_index[r.cited_precedent_id]
                pin = graph.pin_status.get(r.cited_precedent_id, "source_missing")
                verified = verified and pin == "verified"
                cites.append(
                    f"Rule {rid} | {c['case_name']} ({c['citation']}) | sha256:{c['source_sha256'][:12]} | "
                    f"pin:{pin} | interpretation:{graph.attestation_status(r.cited_precedent_id)}"
                )
            cite_str = "; ".join(cites)
            check = "verified" if verified else "unverified"
        else:
            cite_str = f"RuleGraph:no_encoded_bar_triggered | coverage:{ev.get('coverage', {}).get('level', 'unknown')}"
        open_note = ""
        if ev.get("open_questions"):
            open_note = " pending " + ", ".join(str(q.get("id")) for q in ev["open_questions"])
        sentences.append({
            "text": f"Claim '{ev['claim_type']}' evaluated as {ev['status']}{open_note} [{cite_str}].",
            "check": check,
        })

    for br in conditional_tree["branches"]:
        world_str = ", ".join(f"{k}={v}" for k, v in sorted(br["world"].items()))
        cert_str = "Lean4.36.0:certified:zero_axioms" if br.get("lean_certified") else "unverified"
        sentences.append({
            "text": (
                f"Under factual branch ({world_str}), the Nash-optimal package yields Party A={br['utility_a']}, "
                f"Party B={br['utility_b']} (assignment={br['assignment']}) "
                f"[Branch {br['branch_id']} | {cert_str}]."
            ),
            "check": "verified" if br.get("lean_certified") else "unverified",
        })

    for s in sentences:
        s["verified"] = s["check"] == "verified"
    return {
        "sentences": sentences,
        "unverified_count": sum(1 for s in sentences if s["check"] == "unverified"),
        "derived_count": sum(1 for s in sentences if s["check"] == "derived"),
        "graph_hash": graph.graph_hash,
    }


def render_grounded_explanation(
    claim_evaluations: list[dict[str, Any]],
    rules: list[Rule],
    case_index: dict[str, dict[str, Any]],
    contract_terms: list[PinnedContractTermNode],
    facts: list[PinnedFactNode],
    conditional_tree: dict[str, Any],
    sources: dict[str, str] | None = None,
) -> list[str]:
    """Sentence list from `explanation_report`. Every sentence ends with a citation bracket that
    states its pin status; use `explanation_report` to get the per-sentence `verified` flags."""
    report = explanation_report(
        claim_evaluations, rules, case_index, contract_terms, facts, conditional_tree, sources
    )
    return [s["text"] for s in report["sentences"]]
