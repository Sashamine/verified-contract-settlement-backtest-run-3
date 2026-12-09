"""The two reading steps every non-contract test shares, and the rules for combining readers.

Step "find": each reader points at (a) the passage describing what the claim complains of and
(b) passages of contract wording that might speak to it. Pointing is not voting.

Step "decide": for each nominated passage and each thing complained of that two vendors pointed
at, each reader answers one closed question about the passage's own words.

No reader is asked whether a claim succeeds, whether anyone acted in bad faith, or what a court
would do. The combining rules below turn the closed answers into one of a few named results; they
are the part of this module that carries legal weight, and they are deliberately lopsided: a
contract term settles a matter only when all three vendors give the same settling answer about the
passage that at least two of them name as decisive, no vendor read as discretion or a condition any
passage that some vendor named as decisive or as relied on by the decisive passage, and no two
vendors read any other passage that way.

Version 2. Version 1 had an "unclear" answer, defined as "careful readers could differ". On backtest
run 2's opinions the three vendors used it 28, 16 and 3 times out of 138: it measured each model's
guess about other readers, not the clause. Version 2 forces a choice and asks each reader which one
passage decides the matter; disagreement between readers, not a reader's own doubt, leaves it open.
"""
from __future__ import annotations

import json
from typing import Any

from reading.passages import Doc, Group, check_spans, groups

MAX_COMPLAINT_PASSAGES = 2   # per reader; the first is the main one
MAX_COMPLAINT_UNITS = 4      # longest passage pointing at the complaint
MAX_TERM_PASSAGES = 6        # per reader
MAX_TERM_UNITS = 10          # longest nominated passage
MAX_COMPLAINTS = 3           # things complained of carried into the second step
MAX_CANDIDATES = 10          # nominated passages carried into the second step
MIN_AGREE_COMPLAINT = 2      # vendors that must point at the same text as the complaint
VOTES_TO_CONCLUDE = 3        # vendors that must answer a cell before it can settle anything or be "silent"
NONE = "none"                # a reader's way of saying no nominated passage decides the matter

KINDS: dict[str, dict[str, Any]] = {
    "implied_covenant": {
        "claim": "a claim for breach of the implied covenant of good faith and fair dealing in a contract",
        "complaint": (
            "Find the sentences that describe what the responding party did, or failed to do, that this claim "
            "complains of. Point at the conduct itself, not the background to it and not its consequences."
        ),
        "terms": (
            "Find the sentences that quote or describe a term of a written contract between the claimant and the "
            "responding party that might speak to that conduct: a term that permits it, forbids it, requires it, "
            "leaves it to someone's decision, or makes something depend on it."
        ),
        "subject": "the conduct complained of",
        "answers": {
            "permits_fixed": (
                "the passage is a contract term that gives the responding party a right or power to do that very "
                "thing, and the term itself sets the conditions and terms (for example an event, a window of time, a "
                "price, a notice period), leaving the responding party nothing to decide except whether and when to "
                "use the right"
            ),
            "permits_at_discretion": (
                "the passage is a contract term that makes an outcome affecting the claimant depend on the "
                "responding party's approval, consent, determination, valuation or judgment, or requires the "
                "responding party to make a determination, and the conduct complained of is that decision, its "
                "timing, or how it was reached (with or without words such as 'in its sole discretion'). A right "
                "the responding party may simply use or not use is not this answer unless an outcome depends on "
                "its determination"
            ),
            "requires_or_forbids": (
                "the passage is a contract term that requires the very act the responding party is said not to have "
                "done, or forbids the very act it is said to have done. A term on the same subject that is silent "
                "on this act (for example a duty to negotiate, use efforts or cooperate, where the complaint is of "
                "undermining someone else's approval or a payment trigger) is not_about_this"
            ),
            "condition": (
                "the passage is a contract term that makes a right or a payment depend on an event, a measurement, "
                "or an approval by someone other than the responding party, and the conduct complained of is "
                "preventing, delaying or influencing that event, measurement or approval"
            ),
            "not_about_this": "the passage is not a contract term, or is a term that does not speak to that conduct",
        },
        "tie_breaks": [
            "If a term both sets fixed terms and leaves any part of the outcome to the responding party's approval,",
            "determination or judgment, choose permits_at_discretion. If you cannot tell whether a term is about the",
            "very act complained of, choose not_about_this.",
        ],
    },
    "promissory_estoppel": {
        "claim": "a claim for promissory estoppel (enforcing a promise because the claimant relied on it)",
        "complaint": "Find the sentences that state the promise the claimant says it relied on.",
        "terms": (
            "Find the sentences that quote or describe a term of a signed written contract between the claimant "
            "and the responding party that might make that promise or fix the parties' rights on the thing promised."
        ),
        "subject": "the promise relied on",
        "answers": {
            "governs": (
                "the passage is a term of a signed, binding written contract between the claimant and the responding "
                "party that makes this promise, or fixes the parties' rights on the very thing promised (for "
                "example, the promise is of a payment and the term says whether and when that payment is due)"
            ),
            "not_about_this": (
                "the passage is not a term of such a contract (a term sheet or draft that is not binding is not), or "
                "is a term that does not fix the parties' rights on the thing promised. A clause saying only that "
                "the contract is the entire agreement, or that a party did not rely on statements outside it, is "
                "not_about_this"
            ),
        },
    },
}

_RULES = """Rules:
- Work only from the text given here. Do not use anything you may know about this dispute from
  elsewhere, and do not guess how any court ruled or would rule.
- Return ONLY a JSON object in the shape shown, with no commentary."""


def _texts(complaint: Doc, contract: Doc) -> list[str]:
    if complaint is contract:
        return ["-----BEGIN TEXT-----", contract.render(), "-----END TEXT-----"]
    return ["-----BEGIN STATEMENT (the claimant's own account)-----", complaint.render(), "-----END STATEMENT-----", "",
            "-----BEGIN CONTRACT-----", contract.render(), "-----END CONTRACT-----"]


def _intro(kind: str, ref: str, setting: str, claimant: str, respondent: str) -> list[str]:
    return [f"Item {ref}.", setting, f"There is {KINDS[kind]['claim']}, brought by {claimant} (\"the claimant\") against {respondent} "
                     "(\"the responding party\")."]


def build_find_prompt(kind: str, ref: str, setting: str, claimant: str, respondent: str, complaint: Doc, contract: Doc) -> str:
    spec = KINDS[kind]
    one = complaint is contract
    in_complaint, in_contract = ("the text", "the text") if one else ("the STATEMENT", "the CONTRACT")
    return "\n".join([
        "You are pointing at passages. You are not deciding anything.",
        "",
        *_intro(kind, ref, setting, claimant, respondent),
        "",
        f"{'The text is' if one else 'Each document is'} cut into numbered pieces, mostly sentences; each starts with "
        "its number in square brackets. A stray footnote or page number may be stuck to a piece; ignore it. A passage "
        "is a run of pieces, given by its first and last numbers.",
        "",
        f"1. \"complaint\", in {in_complaint}. {spec['complaint']} Give one passage of at most {MAX_COMPLAINT_UNITS} "
        f"pieces: the place that says it most directly. If the claim complains of a second, separate thing, you may "
        f"add one more passage after it. If the text does not show what the claim complains of, give an empty list.",
        f"2. \"terms\", in {in_contract}. {spec['terms']} Nominate freely: nominating a passage does not say that it "
        f"applies. At most {MAX_TERM_PASSAGES} passages of at most {MAX_TERM_UNITS} pieces each; cut a longer term "
        "into two passages. If nothing there quotes or describes such a term, give an empty list.",
        "",
        "Give numbers as plain numbers, without the brackets.",
        "",
        _RULES,
        "",
        '{"complaint": [{"from": <first number>, "to": <last number>}], '
        '"terms": [{"from": <first number>, "to": <last number>}, ...]}',
        "",
        *_texts(complaint, contract),
    ])


def check_find(answer: Any, complaint: Doc, contract: Doc) -> tuple[dict[str, Any] | None, list[str]]:
    """Returns (answer, notes). A usable answer has both lists and no passage pointing outside the
    text; otherwise it is unusable as a whole and that vendor has no say on this item. A passage
    that was too long, or one too many, is clipped and noted."""
    if not isinstance(answer, dict):
        return None, ["the answer is not an object"]
    picked, problems_a, notes_a = check_spans(answer.get("complaint"), complaint, MAX_COMPLAINT_PASSAGES, MAX_COMPLAINT_UNITS)
    terms, problems_b, notes_b = check_spans(answer.get("terms"), contract, MAX_TERM_PASSAGES, MAX_TERM_UNITS)
    if problems_a or problems_b:
        return None, [f"complaint: {p}" for p in problems_a] + [f"terms: {p}" for p in problems_b]
    return {"complaint": picked, "terms": terms}, [f"complaint: {n}" for n in notes_a] + [f"terms: {n}" for n in notes_b]


def _ranked(found: list[Group], most: int) -> list[Group]:
    kept = sorted(found, key=lambda g: (-len(g.readers), g.span))[:most]
    return sorted(kept, key=lambda g: g.span)


def combine_find(finds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """`finds` maps vendor -> checked find answer. Returns the things complained of that two vendors
    pointed at, and every nominated passage (from any vendor), each with an id."""
    complaint_groups = groups({v: f["complaint"] for v, f in finds.items()}, MAX_COMPLAINT_UNITS + 2)
    agreed = _ranked([g for g in complaint_groups if len(g.readers) >= MIN_AGREE_COMPLAINT], MAX_COMPLAINTS)
    nominated = groups({v: f["terms"] for v, f in finds.items()}, MAX_TERM_UNITS + 2)
    candidates = _ranked(nominated, MAX_CANDIDATES)
    return {
        "readers": sorted(finds),
        "complaints": {f"k{i}": g for i, g in enumerate(agreed, start=1)},
        "complaints_pointed_at_by_one": [g for g in complaint_groups if len(g.readers) < MIN_AGREE_COMPLAINT],
        "nobody_found_a_complaint": len(finds) >= VOTES_TO_CONCLUDE and not complaint_groups,
        "candidates": {f"c{i}": g for i, g in enumerate(candidates, start=1)},
        "candidates_dropped": max(0, len(nominated) - len(candidates)),
        "nobody_nominated": not nominated and len(finds) >= VOTES_TO_CONCLUDE,
    }


def build_decide_prompt(kind: str, ref: str, setting: str, claimant: str, respondent: str,
                        complaint: Doc, contract: Doc, found: dict[str, Any]) -> str:
    spec = KINDS[kind]
    complaints, candidates = found["complaints"], found["candidates"]
    example = {"decisive": {kid: {"passage": "<passage id or none>", "relies_on": ["<passage id>", "..."]} for kid in complaints},
               "answers": {cid: {kid: "<answer>" for kid in complaints} for cid in list(candidates)[:1]}}
    lines = [
        "You are answering closed questions about the words of passages. You are not deciding who is right.",
        "",
        *_intro(kind, ref, setting, claimant, respondent),
        "",
        f"{spec['subject'].capitalize()}:",
    ]
    for kid, group in complaints.items():
        lines += [f"  {kid}:", *("    " + line for line in complaint.excerpt(group.span).splitlines())]
    lines += ["", f"Passages of {'the text' if complaint is contract else 'the contract'} to answer about "
                  "(each is shown again in its place in the full text below):"]
    for cid, group in candidates.items():
        lines += [f"  {cid}:", *("    " + line for line in contract.excerpt(group.span).splitlines())]
    lines += [
        "",
        f"First, \"decisive\": for each of {', '.join(complaints)}, name the ONE passage above whose words, read together with",
        "any definition or other term it relies on, most directly decide whether the responding party was allowed,",
        "required or forbidden to do what is complained of, or whether it depended on someone's decision or on a",
        "condition. If none of the passages speaks to it, say \"none\". Under \"relies_on\", list the other passages",
        "above that define a word, or set a determination, that the decisive passage uses (an empty list if none).",
        "",
        f"Then, \"answers\": for each passage, and for each of {', '.join(complaints)}, choose exactly one answer. If you",
        "hesitate between two, choose the one the words support better; there is no answer for doubt.",
        *[f"  {name:<22} {text}" for name, text in spec["answers"].items()],
        *spec.get("tie_breaks", []),
        "",
        "Judge by the words of the term as the text gives them. Whether the responding party kept to the term,",
        "and why it acted, are not your questions. Use the rest of the text only to see what a term's words mean.",
        "",
        _RULES,
        "",
        json.dumps(example) + "  (with an entry for every passage listed)",
        "",
        # The second step sees the contract and the passages complained of, not the rest of the statement.
        *_texts(contract, contract),
    ]
    return "\n".join(lines)


def check_decide(kind: str, answer: Any, found: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """Returns ({"answers": {passage: {complaint: answer}}, "decisive": {complaint: passage or "none"}}, notes).
    A cell, or a decisive pick, that is missing or not allowed is left out with a note; that vendor
    then has no say on it, and it cannot settle anything."""
    allowed = KINDS[kind]["answers"]
    if not isinstance(answer, dict) or not isinstance(answer.get("answers"), dict):
        return None, ["the answer is not an object with answers"]
    cells: dict[str, dict[str, str]] = {}
    notes: list[str] = []
    for cid in found["candidates"]:
        row = answer["answers"].get(cid)
        cells[cid] = {}
        for kid in found["complaints"]:
            value = row.get(kid) if isinstance(row, dict) else None
            if isinstance(value, str) and value in allowed:
                cells[cid][kid] = value
            else:
                notes.append(f"{cid}/{kid}: no usable answer")
    decisive: dict[str, str] = {}
    relies: dict[str, list[str]] = {}
    picks = answer.get("decisive") if isinstance(answer.get("decisive"), dict) else {}
    for kid in found["complaints"]:
        entry = picks.get(kid)
        value = entry.get("passage") if isinstance(entry, dict) else entry
        if isinstance(value, str) and (value in found["candidates"] or value.strip().lower() == NONE):
            decisive[kid] = NONE if value.strip().lower() == NONE else value
        else:
            notes.append(f"decisive/{kid}: no usable pick")
            continue
        listed = entry.get("relies_on", []) if isinstance(entry, dict) else []
        relies[kid] = [c for c in listed if isinstance(c, str) and c in found["candidates"]] if isinstance(listed, list) else []
    return {"answers": cells, "decisive": decisive, "relies_on": relies}, notes


# ---- combining rules ----

SETTLING = {"permits_fixed": "authorised", "requires_or_forbids": "express_duty", "governs": "governs"}
OPENING = ("permits_at_discretion", "condition")
OPEN_RESULT = {"permits_at_discretion": "discretion", "condition": "condition"}


def cell_result(votes: dict[str, str]) -> str:
    """One passage, one thing complained of, the vendors' answers. Returns one of: authorised,
    express_duty, governs (every vendor gave that same answer), discretion, condition, silent
    (every vendor: not about this), interpretation (anything else), unanswered (fewer than three)."""
    said = list(votes.values())
    if len(said) < VOTES_TO_CONCLUDE:
        return "unanswered"
    if len(set(said)) == 1:
        only = said[0]
        return SETTLING.get(only) or OPEN_RESULT.get(only) or "silent"
    if set(said) == {"permits_fixed", "permits_at_discretion"}:
        # Every vendor reads the term as permitting the conduct, and at least one as leaving the
        # responding party a decision: treated as discretionary, which does not defeat the claim.
        return "discretion"
    return "interpretation"


def _majority_open(votes_by_cell: dict[str, dict[str, str]]) -> str | None:
    """'discretion' or 'condition' if at least two vendors gave that answer about any one passage."""
    for answer in OPENING:
        if any(list(votes.values()).count(answer) >= 2 for votes in votes_by_cell.values()):
            return OPEN_RESULT[answer]
    return None


def combine_decide(kind: str, found: dict[str, Any], decides: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """`decides` maps vendor -> checked decide answer. Per thing complained of, in this order:

      discretion, condition
                      two vendors gave that answer about some passage (any passage, decisive or not)
      no_term         three vendors pick "none" as decisive, or three vendors nominated no passage
      authorised, express_duty, governs
                      at least two vendors pick the same passage as decisive, and all three give it
                      that same settling answer (so no vendor read it as discretion or a condition)
      discretion, condition
                      the decisive passage is read that way by every vendor, or as fixed by some and
                      discretionary by the rest
      interpretation  anything else: no agreed decisive passage, or readers differ about it

    A single discretion or condition answer stops a complaint from settling when it is about a passage
    that some vendor named as decisive, or listed as defining a word or setting a determination the
    decisive passage uses. About any other passage it does not; it is reported, so its effect can be
    seen. When three vendors pick "none" although they read some passage the same settling way, the
    result is no_term (open) and that is reported too.
    """
    per: dict[str, dict[str, Any]] = {}
    for kid in found["complaints"]:
        votes_by_cell = {cid: {v: d["answers"][cid][kid] for v, d in decides.items()
                               if kid in d["answers"].get(cid, {})} for cid in found["candidates"]}
        cells = {cid: {"votes": votes, "result": cell_result(votes)} for cid, votes in votes_by_cell.items()}
        picks = {v: d["decisive"][kid] for v, d in decides.items() if kid in d["decisive"]}
        named = [p for p in picks.values() if p != NONE]
        agreed = next((c for c in found["candidates"] if named.count(c) >= 2), None)
        lone_open = [cid for cid, votes in votes_by_cell.items() if any(v in OPENING for v in votes.values())]
        guarded = set(named) | {c for d in decides.values() for c in d.get("relies_on", {}).get(kid, [])}
        majority = _majority_open(votes_by_cell)
        if majority:
            result = majority
        elif (len(picks) >= VOTES_TO_CONCLUDE and not named) or (not found["candidates"] and found["nobody_nominated"]):
            result = "no_term"
        elif agreed is not None and cells[agreed]["result"] in OPEN_RESULT.values():
            result = cells[agreed]["result"]
        elif agreed is not None and cells[agreed]["result"] in SETTLING.values() and not guarded & set(lone_open):
            result = cells[agreed]["result"]
        else:
            result = "interpretation"
        per[kid] = {"result": result, "cells": cells, "decisive_picks": picks, "decisive": agreed,
                    "lone_opening_answer_elsewhere": result in SETTLING.values() and bool(lone_open),
                    "none_despite_a_settling_reading": result == "no_term" and any(
                        c["result"] in SETTLING.values() for c in cells.values())}
    return {"per_complaint": per, "claim": claim_result([p["result"] for p in per.values()])}


def claim_result(results: list[str]) -> str:
    """The claim as a whole, from the result for each thing complained of.

      fails_no_gap           every thing complained of is authorised by the contract's words
      express_term_governs   every one is settled by the contract, at least one by an express duty:
                             the remedy, if any, is for breach of that term, not the implied covenant
      contract_governs       (promissory estoppel) a binding contract makes or governs every promise
      narrowed               some are settled and some are not: the claim goes on, on the rest
      discretion, condition  not barred; whether the discretion was abused or the condition undermined
                             is for whoever decides
      no_term                no term speaks to any of it; whether there is a gap to fill is for whoever decides
      interpretation         what the contract says about it is for whoever decides
      complaint_not_settled  no two vendors pointed at the same text as the thing complained of
    """
    if not results:
        return "complaint_not_settled"
    settled = [r for r in results if r in SETTLING.values()]
    if len(settled) == len(results):
        if all(r == "governs" for r in results):
            return "contract_governs"
        return "fails_no_gap" if all(r == "authorised" for r in results) else "express_term_governs"
    if settled:
        return "narrowed"
    for name in ("discretion", "condition", "interpretation"):
        if name in results:
            return name
    return "no_term"


# Results that say the contract's own words dispose of the claim as pleaded.
FAILS = frozenset({"fails_no_gap", "express_term_governs", "contract_governs"})

__all__ = [
    "KINDS", "FAILS", "NONE", "MIN_AGREE_COMPLAINT", "VOTES_TO_CONCLUDE", "MAX_COMPLAINT_UNITS", "MAX_TERM_UNITS",
    "build_find_prompt", "check_find", "combine_find", "build_decide_prompt", "check_decide",
    "cell_result", "combine_decide", "claim_result",
]
