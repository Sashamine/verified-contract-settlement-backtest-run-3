"""Prompts for the three roles, the formalizer's questionnaire, and the engine adapter.

The formalizer answers a fixed, complete questionnaire for each claim. Every question is defined
in plain words, and every question must be answered: "not_addressed" is an answer, silence is not.
A formalizer that answers "no" or "not_addressed" to everything is valid and will show no false
bars, which is why the scorer always reports missed bars beside false bars.

The adapter feeds the engine AS IT IS. Where reviewers found the engine's rule broader or narrower
than Delaware practice, the questionnaire records the fact that matters (a discretionary right, a
concealment theory, no integration clause, a promise made after signing) and the result carries a
flag, so the report can say how many errors trace to each known gap. The adapter does not paper
over a gap by changing the engine's answer.

A "yes" on the existence or wording of a contract term is treated as established. A "yes" on a
characterisation (the right was used as the contract provides, the contract deals with the promise)
is the formalizer's reading of the complaint's story, not a concession by anyone.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from backtest.schema import (
    CATEGORIES,
    MIN_QUOTE_CHARS,
    ROOT,
    LoadedCase,
    quote_in,
)
from mechanism.claim_pruner import evaluate_claim_graph
from mechanism.rule_graph import RuleGraph, load_rule_graph
from shared.schema import CapTableAndDisputeContext, ClausePacket, PrecedentEntry, TypedClaim

ANSWERS = ("yes", "no", "disputed", "not_addressed")
_ANSWER_TO_STATUS = {"yes": "stipulated", "no": "false", "disputed": "disputed"}

# question id -> plain-language definition, per claim category. The wording is part of the protocol.
QUESTIONS: dict[str, dict[str, str]] = {
    "fraud": {
        "statement_in_contract": (
            "Is at least one of the statements the claimant says was false a representation or warranty "
            "written in the parties' contract itself? Answer no only if the text shows that every such "
            "statement was made outside the contract (for example orally, in a presentation, an email "
            "or a projection)."
        ),
        "anti_reliance_clause": (
            "In a contract the claimant signed, does the claimant itself (alone or together with the other "
            "parties) state either (i) that it did not rely on, is not relying on, or relied only on the "
            "representations written in that contract, or (ii) that it acknowledges or agrees the responding "
            "party made no representations other than those written in that contract? The statement must "
            "cover statements made by or for the responding party. Answer no if the only such language is "
            "(a) a clause saying the contract is the entire agreement or supersedes prior agreements, (b) a "
            "statement made only by the other side that it makes no other representations, or (c) a "
            "non-reliance statement that excepts the responding party."
        ),
        "omission_theory": (
            "Does the claimant say it was deceived, in whole or in part, by the responding party hiding or "
            "failing to disclose facts, as distinct from making false statements?"
        ),
    },
    "implied_covenant": {
        "express_right": (
            "Is the conduct the claimant complains of the use of a specific right, option or power that the "
            "contract's words give the responding party (for example to redeem, terminate, call, withhold "
            "consent, or set an amount)? Answer no if the contract required the responding party to act and "
            "the complaint is that it did not, or the contract is silent on the conduct."
        ),
        "exercised_per_terms": (
            "Leaving aside motive or bad faith, does the text describe the responding party using that right "
            "without reporting any allegation by the claimant that a stated condition (timing, price, notice, "
            "procedure) was not met? Answer disputed if the claimant says a stated condition was not met."
        ),
        "discretion_conferred": (
            "Does the contract leave whether, when or how to use that right to the responding party's "
            "discretion or judgment (for example 'in its sole discretion', 'as it determines') without "
            "itself fixing the terms of use?"
        ),
        "bad_faith_use_alleged": (
            "Does the claimant allege that the responding party used that right in bad faith, arbitrarily, "
            "or to deprive the claimant of what the contract was meant to give it?"
        ),
        "express_breach_also_pleaded": (
            "Does the claimant also plead, in this or another count, that the same conduct breached an express "
            "term of the contract?"
        ),
    },
    "promissory_estoppel": {
        "contract_undisputed": (
            "Is there a written contract between the claimant and the responding party that neither side "
            "says is invalid, unenforceable, never formed, expired, or not binding on the responding party? "
            "Answer disputed if either side says any of those; no if the text shows no such contract."
        ),
        "contract_governs_promise": (
            "Is the promise the claimant relies on itself a term of that contract, or about a matter the "
            "contract's terms expressly deal with? Answer no if the promise concerns something the contract "
            "does not address or is additional to it; disputed if the sides disagree about that."
        ),
        "integration_clause": (
            "Does that contract contain a clause saying it is the entire agreement of the parties or that "
            "it supersedes prior agreements and understandings?"
        ),
        "promise_before_signing": (
            "Was the promise the claimant relies on made before or when that contract was signed? Answer no "
            "if it was made afterwards."
        ),
    },
}
assert set(QUESTIONS) == set(CATEGORIES) - {"other"}

_REGION_RULES = f"""Rules for every answer:
- Work only from the text between the BEGIN and END lines. Do not use anything you may know about
  this dispute from elsewhere, and do not guess how any court ruled.
- A quotation must be copied word for word from the text and be at least {MIN_QUOTE_CHARS} characters long.
  The text was extracted from a PDF: footnote numbers, footnote text and page numbers break into
  sentences. Quote a short passage with none of these inside it and copy it exactly; do not tidy it.
- Return ONLY a JSON object in the shape shown, with no commentary."""


def _wrap(text: str) -> str:
    return "-----BEGIN TEXT-----\n" + text + "\n-----END TEXT-----"


# What each kind of claim is. Labelers use these to say what kind of claim a count is; formalizers
# are told the same words, so both mean the same thing by "fraud".
KINDS = {
    "fraud": (
        "a claim that the claimant was induced to sign a contract by a false statement or by concealment "
        "(fraud, fraudulent inducement, fraudulent concealment). Not: negligent misrepresentation, equitable "
        "fraud, aiding and abetting or conspiracy, statutory or securities fraud, fraudulent transfer, or "
        "deception alleged only after signing."
    ),
    "implied_covenant": (
        "a count for breach of the implied covenant of good faith and fair dealing in a contract, and nothing "
        "else. Not: a count that also pleads breach of an express term; breach of an express good-faith term; "
        "breach of fiduciary duty."
    ),
    "promissory_estoppel": (
        "a claim for promissory estoppel (enforcing a promise because the claimant relied on it), whenever "
        "the promise was made. Not: fraud, breach of an oral contract, unjust enrichment, quantum meruit."
    ),
}
assert set(KINDS) == set(QUESTIONS)


def build_screen_prompt(case: LoadedCase) -> str:
    return "\n".join([
        "You are checking the factual background of a court opinion on a motion to dismiss.",
        "Does the text reveal how the court ruled on the motion, for any claim? For example: it says a count is",
        "dismissed or survives, that the motion is granted or denied, or that the court concludes or holds something",
        "about whether a claim can proceed. A party merely arguing that a claim should be dismissed does not count.",
        "Nor does a ruling by another court, or an earlier order that does not decide a claim now before the court",
        "(leave to amend, dismissal of a party no longer in the case).",
        "If the text reveals the ruling, answer yes and quote the passage. Otherwise answer no.",
        "",
        _REGION_RULES,
        "",
        f'{{"case_ref": "{case.case_ref}", "ruling_revealed": {{"answer": "no"}}}}',
        f'or {{"case_ref": "{case.case_ref}", "ruling_revealed": {{"answer": "yes", "quote": "..."}}}}',
        "",
        _wrap(case.facts),
    ])


def build_label_prompt(case: LoadedCase) -> str:
    return "\n".join([
        "You are recording what a court did with each count on a motion to dismiss. You are given only the",
        "court's analysis. For every count (cause of action) the court rules on, give",
        "the count's label as the text gives it (for example \"Count II\"; if the text gives none, a few words",
        "naming it), the kind of claim, the disposition, the ground, and a quotation of the court's own words",
        "making that ruling. \"The claimant\" means the party bringing that count.",
        "",
        "Kinds of claim (exactly one per count):",
        *[f"  {kind:<20} {text}" for kind, text in KINDS.items()],
        "  other                anything else",
        "A count that pleads more than one of these kinds, or one of them together with another cause of action, is",
        "other. A counterclaim, cross-claim or third-party claim is other, whatever it pleads. Give one entry per",
        "count even where the court decides several together.",
        "",
        "Dispositions:",
        "  dismissed            the count is dismissed in full, for one reason or for several that each cover the whole count",
        "  survived             the motion to dismiss is denied as to the count",
        "  split_by_source      (fraud counts only) the count is dismissed, because of the claimant's own non-reliance",
        "                       statement, to the extent it rests on statements or omissions outside the contract, and",
        "                       survives to the extent it rests on the contract's own representations",
        "  dismissed_by_source  (fraud counts only) the count is dismissed in full: the part resting on statements outside",
        "                       the contract because of the claimant's non-reliance statement, and the part resting on",
        "                       the contract's own representations for a different reason",
        "  partial              the count is dismissed in part and survives in part in any other way",
        "  other                anything else: the court does not reach the count, decides it under a different rule",
        "                       (summary judgment, judgment on the pleadings, leave to amend), or applies the law of",
        "                       another jurisdiction to it",
        "",
        "Ground for a dismissed count (exactly one):",
        "  anti_reliance                            the claimant's own contractual statement that it did not rely on (or",
        "                                           relied only on, or that there were no representations beyond) the",
        "                                           contract's representations defeats the count",
        "  integration_clause_bars_promissory_fraud an entire-agreement clause, without a non-reliance statement, bars",
        "                                           fraud based on promises or statements of future intent, or reliance",
        "                                           was unreasonable because the writing contradicts the oral statement",
        "  express_right_bars_implied_covenant      the court points to a contract term that permits the responding party",
        "                                           to do what it did (redeem, terminate, amend, withhold consent, decide",
        "                                           in its discretion, choose among listed options) and holds the implied",
        "                                           covenant cannot limit it. Use this even if the court also says there",
        "                                           is 'no gap'.",
        "  implied_covenant_no_gap_or_duplicative   any other holding that there is no room for an implied term: the",
        "                                           contract sets a duty or standard binding the responding party on the",
        "                                           subject, the count repeats the contract count, no implied term is",
        "                                           identified, or the claimant seeks a protection it could have bargained",
        "                                           for; and the court does not rest on a term permitting the act",
        "  contract_governs_bars_estoppel           promissory estoppel is unavailable because an enforceable contract",
        "                                           contains or governs the promise",
        "  other_ground                             any other reason",
        "If the court gives more than one reason, each enough on its own to dismiss the whole count, choose:",
        "(1) anti_reliance for a fraud count, express_right_bars_implied_covenant for an implied covenant count, or",
        "contract_governs_bars_estoppel for a promissory estoppel count, if it is one of the reasons; (2) otherwise",
        "another listed ground; (3) otherwise other_ground. A reason the court mentions but does not rest on does not",
        "count. Different reasons for different parts of a count are not 'more than one reason' for the whole count:",
        "if different parts of a count fail for different reasons (and it is not dismissed_by_source), the ground is",
        "other_ground.",
        "",
        "Ground for a count that survived (exactly one), about the bar that fits the count: non-reliance for a",
        "fraud count, an express contractual right for an implied covenant count, a governing contract for a",
        "promissory estoppel count:",
        "  bar_rejected     the court considered that bar and held it does not apply",
        "  bar_not_decided  that bar was raised but left for a fuller record, or the contract was held ambiguous",
        "  bar_not_raised   the court does not discuss that bar for this count (always this for a count of kind other)",
        "",
        "For split_by_source and dismissed_by_source the ground is always anti_reliance. For partial and other the",
        "ground is none.",
        "",
        _REGION_RULES,
        "",
        f'{{"case_ref": "{case.case_ref}", "claims": [{{"count_label": "Count I", "category": "fraud", "disposition": "dismissed", '
        '"ground": "anti_reliance", "quote": "..."}]}',
        "",
        _wrap(case.analysis),
    ])


def build_formalize_prompt(case: LoadedCase) -> str:
    """The same questionnaire for every case: all three kinds of claim, whether or not the case has
    them. Nothing from the labelers or the court's analysis is in this prompt, not even which
    kinds of claim the court ruled on. Only the kinds the labelers found are scored afterwards."""
    example = next(iter(QUESTIONS))
    lines = [
        "You are answering fixed questions about the factual background of a court opinion on a motion to",
        "dismiss. The background recites the facts as the plaintiff alleged them. The complaint may or may not",
        "include a claim of each kind listed below; where it does, the claim is brought by the plaintiff (\"the",
        "claimant\") against a defendant (\"the responding party\").",
        "",
        "For each kind of claim below, answer EVERY question listed for it with one of:",
        "  yes            the text shows it",
        "  no             the text shows the contrary",
        "  disputed       the text says the parties disagree about it",
        "  not_addressed  the text does not say",
        "The text may not describe the claims. If it does not show what conduct, statement or promise a question is",
        "about, answer not_addressed. Do not guess.",
        f"Give a quotation for every yes, no or disputed answer. If no passage of at least {MIN_QUOTE_CHARS} characters",
        "supports an answer, answer not_addressed instead. An answer whose quotation is not found in the text is",
        "treated as not_addressed.",
        "",
        _REGION_RULES,
        "",
        f'{{"case_ref": "{case.case_ref}", "claims": [{{"category": "{example}", "answers": '
        '{"<question id>": {"answer": "yes", "quote": "..."}, "<question id>": {"answer": "not_addressed"}}}, ...]}',
        f"with one entry for each of: {', '.join(QUESTIONS)}.",
        "",
        "Kinds of claim and their questions:",
    ]
    for kind in QUESTIONS:
        lines.append(json.dumps({"category": kind, "this kind of claim is": KINDS[kind], "questions": QUESTIONS[kind]},
                                ensure_ascii=False, indent=1))
    lines += ["", _wrap(case.facts)]
    return "\n".join(lines)


def validate_formalization(case: LoadedCase, response: Any) -> tuple[list[str], dict[str, Any] | None, list[str]]:
    """Returns (fatal problems, answers by kind of claim, notes).

    A usable formalization answers every question of every kind of claim and nothing else. A yes, no or
    disputed answer whose quotation is not in the FACTS region is treated as not_addressed, with a
    note: an answer the text does not back counts for nothing, but one slip does not void a run
    that cannot be repeated. (Dropping an answer can never help the engine avoid a miss.)
    """
    if not isinstance(response, dict) or not isinstance(response.get("claims"), list):
        return ["response must be an object with a list of claims"], None, []
    problems: list[str] = []
    if response.get("case_ref") != case.case_ref:
        problems.append(f"case_ref is not {case.case_ref!r}")
    expected = sorted(QUESTIONS)
    entries = response["claims"]
    if not all(isinstance(e, dict) and isinstance(e.get("category"), str) for e in entries):
        return problems + ["every claim must be an object with a category"], None, []
    if sorted(e["category"] for e in entries) != expected:
        return problems + [f"there must be exactly one entry for each of {expected}"], None, []
    cleaned: dict[str, dict[str, dict[str, Any]]] = {}
    notes: list[str] = []
    for entry in entries:
        kind = entry["category"]
        questions = QUESTIONS[kind]
        answers = entry.get("answers")
        if set(entry) - {"category", "answers"} or not isinstance(answers, dict):
            problems.append(f"{kind}: a claim holds a category and an object of answers, nothing else")
            continue
        if set(answers) != set(questions):
            problems.append(f"{kind}: every one of {sorted(questions)} must be answered, and nothing else")
            continue
        cleaned[kind] = {}
        for qid, item in answers.items():
            if not isinstance(item, dict) or not isinstance(item.get("answer"), str) or item["answer"] not in ANSWERS \
                    or set(item) - {"answer", "quote", "offset"}:
                problems.append(f"{kind}.{qid}: needs an answer that is one of {ANSWERS}, with its quote")
                continue
            answer = item["answer"]
            if answer != "not_addressed" and not quote_in(case.facts, item.get("quote")):
                notes.append(f"{kind}.{qid}: answered {answer} but the quote is not in the FACTS region; treated as not_addressed")
                cleaned[kind][qid] = {"answer": "not_addressed", "quote": "", "dropped": True}
            else:
                cleaned[kind][qid] = {"answer": answer, "quote": item.get("quote") if answer != "not_addressed" else ""}
    return (problems, None, []) if problems else ([], cleaned, notes)


def _neutral_context(case_id: str) -> CapTableAndDisputeContext:
    return CapTableAndDisputeContext(
        scenario_id=case_id, title="backtest", total_company_shares_before=0, other_shareholders_shares=0,
        founder_vested_shares=0, founder_unvested_shares=0, repurchase_cost_per_share_cents=0,
        founder_share_value_cents=0, investor_share_cost_cents=0, company_escrow_cash_cents=0,
        series_a_senior_pref_cents=0, written_cure_notice_given=False, cure_days_afforded=0, days_since_closing=0,
        founder_arb_cost_cents=0, investor_arb_cost_cents=0,
    )


def engine_result(case_id: str, category: str, answers: dict[str, dict[str, Any]], graph: RuleGraph | None = None,
                  root: Path = ROOT, part: str | None = None) -> dict[str, Any]:
    """Run one formalized claim through the engine's graph view.

    Returns {"engine": "barred" | "open" | "not_barred", "rules": [...], "note": ..., "flags": [...]}.
    Only a rule of the rule graph barring the claim counts as "barred". Every contract term starts
    absent and is present only if the formalizer answered yes: no default from any sample contract
    is used. `part="outside_contract"` evaluates only the part of a fraud count that rests on
    statements outside the contract (used when a court split the count by source).

    Flags name a recorded fact that bears on a known gap between the engine's rule and Delaware
    practice. They never change the engine's answer.
    """
    graph = graph or load_rule_graph()
    flags: list[str] = []

    def said(qid: str) -> str:
        return answers[qid]["answer"]

    def position(qid: str) -> str | None:
        return _ANSWER_TO_STATUS.get(said(qid))

    def out(engine: str, rules: list[str] | None = None, note: str = "") -> dict[str, Any]:
        return {"engine": engine, "rules": rules or [], "note": note, "flags": sorted(flags)}

    contract = {"has_explicit_anti_reliance_clause": False, "has_integration_clause": False,
                "express_repurchase_call_right": False, "cure_notice_required_for_cause": False}
    replies: dict[str, str] = {}
    if category == "fraud":
        if said("omission_theory") == "yes":
            flags.append("omission_theory")
        where = "no" if part == "outside_contract" else said("statement_in_contract")
        if where == "yes":
            claim_type = "intentional_contractual_fraud"
        elif where == "no":
            claim_type = "extra_contractual_fraud"
        else:
            # Whether the statement sits inside the contract decides which rule could apply. If the
            # text does not settle it, the engine cannot bar the claim.
            return out("open", note="whether the statement is inside the contract is not settled")
        contract["has_explicit_anti_reliance_clause"] = said("anti_reliance_clause") == "yes"
        if said("anti_reliance_clause") == "disputed" and claim_type == "extra_contractual_fraud":
            return out("open", note="whether there is an anti-reliance clause is disputed")
    elif category == "implied_covenant":
        claim_type = "implied_covenant_override_express_right"
        if said("discretion_conferred") == "yes" and said("bad_faith_use_alleged") == "yes":
            flags.append("discretionary_right")
        if said("express_breach_also_pleaded") == "yes":
            flags.append("express_breach_also_pleaded")
        contract["express_repurchase_call_right"] = said("express_right") == "yes"
        if said("express_right") == "disputed":
            return out("open", note="whether the contract grants the right is disputed")
        if position("exercised_per_terms"):
            replies["express_contractual_right_exercised_per_terms"] = position("exercised_per_terms")
    elif category == "promissory_estoppel":
        claim_type = "pre_signing_term_sheet_promise"
        integrated = said("integration_clause") == "yes"
        before = said("promise_before_signing")
        # Delaware courts bar estoppel where an enforceable contract contains or governs the promise.
        # The engine's rule, as encoded, also wants full integration and a pre-signing promise.
        flags += [] if integrated else ["no_integration_clause"]
        flags += {"yes": [], "no": ["promise_not_before_signing"]}.get(before, ["promise_timing_not_shown"])
        flags += [] if said("contract_undisputed") == "yes" else ["contract_status_not_established"]
        if before != "yes":
            return out("not_barred", note="the engine's rule covers only promises shown to be made before signing")
        contract["has_integration_clause"] = integrated
        undisputed = position("contract_undisputed")
        if undisputed == "stipulated" and not integrated:
            undisputed = None  # enforceable but not shown to be fully integrated: the rule's condition is not met
        if undisputed:
            replies["fully_integrated_enforceable_contract"] = undisputed
        if position("contract_governs_promise"):
            replies["contract_governs_the_promise_at_issue"] = position("contract_governs_promise")
    else:
        raise ValueError(f"category {category!r} is not scored")

    base = ClausePacket.from_dict(json.loads((root / "clause" / "CLAUSE_PACKET.json").read_text(encoding="utf-8")))
    clause = replace(base, **contract)
    governing = [r.cited_precedent_id for r in graph.rules if r.target_claim_type == claim_type and r.kind == "bar"]
    claim = TypedClaim(
        claim_id=case_id, claimant="founder", claim_type=claim_type, cited_entry_ids=governing,
        required_elements=[], premises=[], gross_damages_cents=0, disputed_unvested_shares=0,
        disputed_vested_shares=0, merits_win_prob_bps=0,
    )
    index = {eid: PrecedentEntry.from_dict(e) for eid, e in graph.cases.items()}
    evaluation = evaluate_claim_graph(claim, clause, _neutral_context(case_id), index, graph, bar_replies=replies)
    rule_steps = [s for s in evaluation.derivation if s.get("kind") in ("rule_bar", "holding_bar") and s.get("rule_id")]
    barring = sorted({s["rule_id"] for s in rule_steps if s["effect"] == "bars"})
    if barring:
        return out("barred", barring)
    if any(s["effect"] == "open" for s in rule_steps):
        return out("open", note="a bar's conditions are not established")
    return out("not_barred")


__all__ = [
    "ANSWERS", "QUESTIONS", "KINDS", "build_screen_prompt", "build_label_prompt", "build_formalize_prompt",
    "validate_formalization", "engine_result",
]
