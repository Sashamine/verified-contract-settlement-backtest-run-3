"""From what the readers established to both sides' cases and a proposal.

No model is called here. The steps are:

1. Build the contract's terms from the agreed answers. Every term must be settled.
2. Turn each complaint a statement makes into a claim and run it through the rule graph. Every
   encoded bar is tested against every claim, whether or not the other side thought of it.
3. A fact counts as established only when the agreed facts say so, both sides say so, or the side
   it counts against concedes it. Anything else is an open question, with the side to ask.
4. An amount counts as fixed only when the agreed facts give it or the side that would pay
   accepts it. The claimant's own figure is otherwise a question.
5. Work out, for every way the open questions could be answered, which claims hold, and collect
   the distinct outcomes. For each: what the claims that hold come to, and separately any swap
   both sides might prefer by their own declared values.

The result is never a probability.
"""
from __future__ import annotations

import itertools
import os
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from flow.forms import (
    DERIVED, EXCLUSIVE, FACTS, FORMS, KNOWN_GAPS, NEEDS_SEPARATION, NOT_HANDLED, PARTIES, RULE_IN_WORDS, fact_text,
)
from flow.intake import FLOW_VERSION, Dispute
from kernel.verify_settlement import verify_settlement_with_lean
from mechanism.claim_pruner import admitted_evaluation, evaluate_claim_graph
from mechanism.rule_graph import RuleGraph, load_rule_graph
from mechanism.zopa_pareto import build_conserved_package, expected_arbitration_outcome, solve_zopa_and_pareto
from shared.schema import (
    CapTableAndDisputeContext, ClausePacket, FactualPremise, PrecedentEntry, TypedClaim,
)

MAX_QUESTIONS = 10
MAX_OUTCOMES = 8
NO_CAP_CENTS = 10**14
NO_SURVIVAL_LIMIT_DAYS = 36_500
_DOCTRINE_STEPS = {"rule_bar", "holding_bar", "rule_necessary_elements", "premise", "contract_term"}
OTHER = {"founder": "investor", "investor": "founder"}


# --------------------------------------------------------------------------------------------
# Contract terms
# --------------------------------------------------------------------------------------------
def contract_terms(dispute: Dispute, items: dict[str, dict]) -> tuple[ClausePacket | None, dict[str, Any], list[str], list[str]]:
    """(clause, raw answers, blocking problems, notes). The clause is None until every term is settled."""
    values = {key.split("/", 1)[1]: item for key, item in items.items() if key.startswith("contract/")}
    blocking = [f"contract/{q}: {item['why']}" for q, item in values.items() if item["basis"] == "unresolved"]
    if blocking:
        return None, {}, blocking, []
    v = {q: item["value"] for q, item in values.items()}
    notes: list[str] = []
    if v["governing_law_delaware"] != "yes":
        return None, v, ["the contract is not governed by Delaware law, which is all the rule graph covers"], []
    basket_type = v["indemnity_basket_type"]
    if basket_type == "none":
        basket_type, basket = "deductible", 0
    else:
        basket = v["indemnity_basket_dollars"] * 100
    cap = v["indemnity_cap_dollars"] * 100
    if cap == 0:
        cap = NO_CAP_CENTS
        notes.append("No indemnity cap is stated; none is applied.")
    survival = v["indemnity_survival_days"]
    if survival == 0:
        survival = NO_SURVIVAL_LIMIT_DAYS
        notes.append("No time limit for indemnity claims is stated; none is applied.")
    if not 1 <= v["settlement_period_days"] <= 60:
        notes.append("The contract has no settlement period of 1 to 60 days before arbitration.")
    clause = ClausePacket(
        packet_id=f"FLOW-{dispute.dispute_id}", version=f"flow-{FLOW_VERSION}", governing_law="Delaware",
        confidentiality_regime="FRE_408_AND_DELAWARE_DRE_408" if v["settlement_talks_confidential"] == "yes" else "NONE_STATED",
        pre_arbitration_gate_days=v["settlement_period_days"], arbitration_fallback="as the contract provides",
        cure_notice_required_for_cause=v["cause_needs_written_notice_and_cure"] == "yes",
        cure_window_days=v["cure_period_days"],
        # Only the Founder brings a fraud claim in this dispute form, so the clause that matters is
        # the Founder's own statement of non-reliance.
        has_explicit_anti_reliance_clause=v["founder_disclaims_reliance"] == "yes",
        has_integration_clause=v["integration_clause"] == "yes",
        express_repurchase_call_right=v["company_repurchase_right"] == "yes",
        double_trigger_acceleration_pct=min(100, v["acceleration_percent"]),
        indemnity_basket_cents=basket, indemnity_basket_type=basket_type,
        indemnity_cap_cents=max(cap, basket), indemnity_survival_days=survival,
        calderbank_fee_shifting_enabled=v["fee_shifting_on_rejected_proposal"] == "yes",
        calderbank_zopa_buffer_bps=min(5000, v["fee_shifting_margin_percent"] * 100),
        delaware_public_policy_carveouts=[],
    )
    return clause, v, [], notes


# --------------------------------------------------------------------------------------------
# Facts and figures
# --------------------------------------------------------------------------------------------
class Record:
    """What the agreed facts and each side say, as the readers established it."""

    def __init__(self, items: dict[str, dict]) -> None:
        self.items = items

    def position(self, fact: str, source: str) -> str | None:
        """'true', 'false', 'silent', or None when the readers could not settle what that text says."""
        item = self.items[f"fact/{fact}/{source}"]
        return None if item["basis"] == "unresolved" else item["value"]

    def number(self, name: str, source: str) -> int | None:
        """The figure that text gives, or None when it gives none or the readers could not settle it."""
        item = self.items[f"number/{name}/{source}"]
        return None if item["basis"] == "unresolved" else item["value"]

    def anyone_denies(self, fact: str) -> bool:
        """Whether any reader took any of the three texts to deny the fact."""
        return any(r and r["value"] == "false" for source in ("agreed", "founder", "investor")
                   for r in self.items[f"fact/{fact}/{source}"].get("readers", {}).values())

    def standing(self, fact: str) -> tuple[str, str]:
        """Why a fact is open and who should be asked: (state, ask)."""
        positions = {p: self.position(fact, p) for p in PARTIES}
        unclear = [p for p in PARTIES if positions[p] is None]
        if unclear:
            return "readers_disagree", unclear[0] if len(unclear) == 1 else "both"
        spoke = [p for p in PARTIES if positions[p] in ("true", "false")]
        if len(spoke) == 2:
            return "contested", "whoever decides the dispute"
        if len(spoke) == 1:
            return "unanswered", OTHER[spoke[0]]
        return "nobody_addresses", "both"

    def premise(self, fact: str, claimant: str, forced: dict[str, bool]) -> tuple[str, str]:
        """(status, how) of a fact the claimant must show. Nothing here turns silence, or a read
        the readers could not settle, into a result: those stay open."""
        agreed = self.position(fact, "agreed")
        if agreed == "true":
            return "stipulated", "in the agreed facts"
        if agreed == "false":
            return "false", "the agreed facts say otherwise"
        own, other = self.position(fact, claimant), self.position(fact, OTHER[claimant])
        if own == "false":
            return "false", "the claimant's own statement denies it"
        if fact in forced:  # an answer only settles what is open for this claim
            return ("stipulated", "answered yes") if forced[fact] else ("false", "answered no")
        if other == "true":
            return "stipulated", "both sides say so" if own == "true" else "conceded in the other side's statement"
        return "disputed", "open"

    def bar_sides(self, fact: str, claimant: str, forced: dict[str, bool]) -> tuple[str | None, str | None]:
        """(claimant's reply, respondent's assertion) on a condition of a bar."""
        agreed = self.position(fact, "agreed")
        if agreed in ("true", "false"):
            return ("stipulated", None) if agreed == "true" else (None, "false")
        if self.position(fact, OTHER[claimant]) == "false" and self.position(fact, claimant) != "true":
            return None, "false"  # the side relying on the bar itself denies its condition
        if fact in forced:
            return ("stipulated", None) if forced[fact] else (None, "false")
        word = {"true": "stipulated", "false": "false", "silent": None, None: "disputed"}
        return word[self.position(fact, claimant)], word[self.position(fact, OTHER[claimant])]


def element_status(element: str, claimant: str, record: Record, clause: ClausePacket, terms: dict[str, Any],
                   forced: dict[str, bool]) -> tuple[str, str, list[str]]:
    """(status, how, questions it is open on) for one element of a claim. Two elements are
    conclusions, and the readers are not asked for conclusions: they are worked out from the
    contract's terms and plain facts, and fall back to what the sides say only where those do not
    settle them."""
    def plain(fact: str) -> tuple[str, str, list[str]]:
        status, how = record.premise(fact, claimant, forced)
        return status, how, [fact] if status == "disputed" else []

    if element == "termination_in_protected_period":
        if record.position(element, "agreed") in ("true", "false"):
            return plain(element)  # what the sides have agreed is not second-guessed from dates
        months = terms.get("protected_period_months_after_change_of_control", 0)
        name = "days_from_change_of_control_to_termination"
        days = record.number(name, "agreed")
        if days is None and record.number(name, "founder") == record.number(name, "investor"):
            days = record.number(name, "founder")
        if months and days is not None:
            how = f"{days} days after the change of control by the dates given; the contract's period runs {months} months"
            if days <= months * 28:
                return "stipulated", how, []
            if days > months * 31:
                return "false", how, []
        return plain(element)
    if element == "termination_not_for_cause":
        source = DERIVED[element]["from"]
        # What the sides say about "for Cause", turned round.
        agreed = record.position(source, "agreed")
        if agreed == "false":
            said = ("stipulated", "in the agreed facts")
        elif agreed == "true":
            said = ("false", "the agreed facts say it was for Cause")
        elif record.position(source, "founder") == "true":
            said = ("false", "the claimant's own statement says it was for Cause")
        elif element in forced:
            said = ("stipulated", "answered yes") if forced[element] else ("false", "answered no")
        elif record.position(source, "investor") == "false":
            said = ("stipulated", "conceded in the other side's statement")
        else:
            said = ("disputed", "open")
        # Where the contract makes written notice a condition of a termination for Cause and counts
        # a termination that misses it as one without Cause, the notice question decides it.
        if clause.cure_notice_required_for_cause and terms.get("defective_cause_termination_is_without_cause") == "yes":
            notice = record.premise("written_notice_of_default", "investor", forced)[0]
            if notice == "false":
                return ("stipulated", "no written notice was given, and the contract counts a termination for Cause "
                        "without it as a termination without Cause", [])
            if notice == "disputed" and said[0] != "stipulated":
                return "disputed", "open", ["written_notice_of_default"] + ([element] if said[0] == "disputed" else [])
        return said[0], said[1], [element] if said[0] == "disputed" else []
    return plain(element)


def _context(dispute: Dispute, clause: ClausePacket, record: Record, forced: dict[str, bool]) -> tuple[CapTableAndDisputeContext, bool]:
    """The dispute's numbers for one set of answers. Also says whether the number of cure days is
    an open question that matters."""
    n = dispute.data["agreed_numbers"]
    declared = dispute.data["declared"]
    notice, _ = record.premise("written_notice_of_default", "investor", forced)
    agreed_days = record.number("cure_days_afforded", "agreed")
    founder_days, investor_days = record.number("cure_days_afforded", "founder"), record.number("cure_days_afforded", "investor")
    days_open = False
    if not (clause.cure_notice_required_for_cause and clause.cure_window_days > 0):
        days = clause.cure_window_days
    elif agreed_days is not None:
        days = agreed_days
    elif founder_days is not None and founder_days == investor_days:
        days = founder_days
    elif "cure_days_sufficient" in forced:
        days = clause.cure_window_days if forced["cure_days_sufficient"] else 0
    else:
        days, days_open = clause.cure_window_days, True
    vested, unvested, others = n["founder_vested_shares"], n["founder_unvested_shares"], n["other_shareholders_shares"]
    if not dispute.data["founder_employment_ended"]:
        # The engine's share arithmetic is for a separation: unvested shares that do not vest go
        # back to the Company. While the Founder is still employed nothing happens to the shares,
        # so they are counted with everyone else's and no package can move them.
        vested, unvested, others = 0, 0, others + vested + unvested
    ctx = CapTableAndDisputeContext(
        scenario_id=dispute.dispute_id, title=str(dispute.data.get("title", dispute.dispute_id)),
        total_company_shares_before=n["total_company_shares_before"],
        other_shareholders_shares=others,
        founder_vested_shares=vested, founder_unvested_shares=unvested,
        repurchase_cost_per_share_cents=n["repurchase_cost_per_share_cents"],
        founder_share_value_cents=declared["founder"]["share_value_cents"],
        investor_share_cost_cents=declared["investor"]["share_cost_cents"],
        company_escrow_cash_cents=n["company_escrow_cash_cents"],
        series_a_senior_pref_cents=n["series_a_senior_pref_cents"],
        # A notice that is asserted but not conceded is treated as given here so that the question
        # stays open on the claim itself instead of being closed by the contract check.
        written_cure_notice_given=notice in ("stipulated", "disputed"),
        cure_days_afforded=days, days_since_closing=n["days_since_closing"],
        # Neither side's cost of going on enters the arithmetic. See `settle`.
        founder_arb_cost_cents=0, investor_arb_cost_cents=0,
        founder_warrant_extension_value_per_month_cents=declared["founder"].get("warrant_extension_value_per_month_cents", 0),
        investor_warrant_extension_cost_per_month_cents=declared["investor"].get("warrant_extension_cost_per_month_cents", 0),
        max_warrant_extension_months=n.get("max_warrant_extension_months", 0),
    )
    return ctx, days_open


def _amounts(form: str, record: Record, forced: dict[str, bool]) -> dict[str, Any]:
    """What the claimant asks, and what is counted.

    For a claim on the contract's own terms: a figure in the agreed facts settles it (a higher ask
    is cut to it). Without one, what the other side accepts is the least that is owed, and anything
    asked above that is an open question. Answering that question NO leaves the least that is owed
    in place and the rest to be decided. For the other claims the amount is part of the question of
    whether the claim succeeds.
    """
    spec = FORMS[form]
    claimant = spec["claimant"]
    source_form = spec.get("derived_from", form)
    asked: dict[str, int] = {}
    assess: dict[str, int] = {}   # the figures the claim is tested on
    least: dict[str, int] = {}    # what is owed if the open part of the amount is answered NO
    notes: list[str] = []
    open_fields: list[str] = []
    for field in spec["amounts"]:
        key = f"{source_form}.{field}"
        claimed = record.number(key, claimant) or 0
        asked[field] = assess[field] = least[field] = claimed
        if claimed == 0 or spec["family"] == "doctrine" or field == "vested_shares":
            continue  # vested shares are limited by the agreed share count
        label = field.replace("_", " ")
        agreed = record.number(key, "agreed")
        if agreed is not None:
            if claimed > agreed:
                assess[field] = least[field] = agreed
                notes.append(f"asks {claimed:,} ({label}); the agreed facts give {agreed:,}, which is what is counted")
            continue
        accepted = min(claimed, record.number(key, OTHER[claimant]) or 0)
        if accepted == claimed:
            continue  # the other side accepts the figure asked
        open_fields.append(field)
        least[field] = accepted
        notes.append(f"asks {claimed:,} ({label}); not in the agreed facts"
                     + (f"; the other side accepts {accepted:,}, which is the least that is owed" if accepted else ""))
    answer = forced.get(f"amount:{form}")
    return {"asked": asked, "assess": assess, "least": least, "notes": notes,
            "open": bool(open_fields) and answer is None, "undecided": bool(open_fields) and answer is False,
            "missing": not any(asked.values())}


# --------------------------------------------------------------------------------------------
# One claim
# --------------------------------------------------------------------------------------------
_TERM_REASONS = {
    "missing_written_cure_notice_precondition":
        "The contract requires a written notice before a termination for Cause, and none was given.",
    "insufficient_cure_window_days":
        "The Founder was given fewer days to cure than the contract requires.",
    "expired_indemnity_survival_window":
        "The claim comes after the period the contract allows for indemnity claims.",
    "below_indemnity_basket":
        "The loss claimed does not exceed the contract's indemnity threshold.",
}


def _reason(step: dict[str, Any], graph: RuleGraph) -> dict[str, Any] | None:
    if step["effect"] not in ("bars", "unsupported"):
        return None
    source = step.get("source") or {}
    rule = graph.rules_by_id.get(step.get("rule_id", ""))
    if rule is not None:
        checked = source.get("pin_status") == "verified"
        return {"text": RULE_IN_WORDS.get(rule.rule_id, rule.rationale),
                "label": "encoded rule; quotation verified" if checked else "encoded rule; quotation not verified",
                "rule_id": rule.rule_id,
                "authority": f"{source.get('case_name')}, {source.get('citation')}" if source.get("case_name") else rule.cited_precedent_id}
    tag = str(step.get("legacy_tag") or step.get("detail") or "")
    if step["kind"] == "contract_term":
        return {"text": _TERM_REASONS.get(tag.split(":")[0], tag), "label": "contract term"}
    if step["kind"] == "premise" and tag.startswith("unsatisfied_factual_premise:"):
        fact = tag.split(":")[1]
        known = fact in FACTS or fact in DERIVED
        return {"text": f"A fact the claim needs is not so: {fact_text(fact) if known else fact}", "label": "fact", "fact": fact}
    return {"text": tag, "label": "engine"}


def evaluate_form(
    form: str, dispute: Dispute, clause: ClausePacket, terms: dict[str, Any], record: Record,
    graph: RuleGraph, index: dict[str, PrecedentEntry], forced: dict[str, bool],
) -> dict[str, Any]:
    """Verdict on one claim for one set of answers to the open questions (`forced`)."""
    spec = FORMS[form]
    claimant = spec["claimant"]
    amounts = _amounts(form, record, forced)
    result: dict[str, Any] = {
        "form": form, "name": spec["name"], "claimant": claimant, "claim_type": spec["claim_type"],
        "family": spec["family"], "built_by_the_flow": "derived_from" in spec,
        "asked": amounts["asked"], "counted": amounts["assess"], "amount_notes": amounts["notes"],
        "reasons": [], "questions": [], "relied_on": [], "known_gaps": KNOWN_GAPS.get(form, []), "note": None,
    }
    if amounts["missing"]:
        return {**result, "verdict": "no_amount", "state": "no_amount", "_key": ("no_amount", (), None),
                "basis": "the statement makes this complaint but gives no figure the readers could settle"}
    if form in NEEDS_SEPARATION and not dispute.data["founder_employment_ended"]:
        return {**result, "verdict": "fails", "state": "fails", "_key": ("fails", (), None), "basis": "not_made_out", "reasons": [
            {"text": "The Founder's employment has not ended, and this claim only arises when it has.",
             "label": "agreed in dispute.json"}]}
    ctx, days_open = _context(dispute, clause, record, forced)
    variant = None
    if form == "warranty_fallback" and terms.get("known_falsity_removes_limits") == "yes" and record.premise(
            "seller_knew_falsity_or_seller_itself_lied", claimant, forced)[0] == "stipulated":
        # The contract lifts its threshold and cap where the giver knew the representation was false.
        clause = replace(clause, indemnity_basket_cents=0, indemnity_cap_cents=NO_CAP_CENTS)
        variant = "in_full"
    elements = list(spec["elements"])
    if form == "cause_repurchase" and not clause.cure_notice_required_for_cause:
        elements = [e for e in elements if e not in spec["notice_elements"]]
    worked = {e: element_status(e, claimant, record, clause, terms, forced) for e in elements}
    statuses = {e: (status, how) for e, (status, how, _) in worked.items()}
    opens = {e: asks for e, (_, _, asks) in worked.items()}
    premises = [FactualPremise(e, fact_text(e), statuses[e][0]) for e in elements]
    cites = [r.cited_precedent_id for r in graph.rules if r.target_claim_type == spec["claim_type"]
             and (spec["family"] == "doctrine" or not r.trigger_contract_flag
                  or bool(getattr(clause, str(r.trigger_contract_flag), False)))]
    counted = amounts["assess"]
    claim = TypedClaim(
        claim_id=form, claimant=claimant, claim_type=spec["claim_type"], cited_entry_ids=cites,
        required_elements=elements, premises=premises,
        gross_damages_cents=counted.get("cash_dollars", 0) * 100,
        disputed_unvested_shares=counted.get("unvested_shares", 0),
        disputed_vested_shares=counted.get("vested_shares", 0), merits_win_prob_bps=0,
    )
    replies: dict[str, str] = {}
    bar_facts: dict[str, str] = {}
    condition_fact = dict(spec.get("bar_conditions", {}))
    for condition, fact in condition_fact.items():
        if condition == "fully_integrated_enforceable_contract" and not clause.has_integration_clause:
            bar_facts[condition] = "false"  # the contract itself has no integration clause
            continue
        if fact == "contract_valid_and_binding" and fact not in forced and not record.anyone_denies(fact):
            # A signed contract that nobody challenges is taken as valid and binding. Readers split
            # on whether a statement "says" so; what matters is that no text denies it.
            replies[condition] = "stipulated"
            continue
        reply, assertion = record.bar_sides(fact, claimant, forced)
        if reply:
            replies[condition] = reply
        if assertion:
            bar_facts[condition] = assertion
    evaluation = evaluate_claim_graph(claim, clause, ctx, index, graph, bar_facts=bar_facts, bar_replies=replies)
    steps = evaluation.derivation
    if spec["family"] == "doctrine":
        # For these claims the engine knows only what defeats them. Steps that merely record that
        # the claimant has not proved a bar's own conditions are not counted.
        steps = [s for s in steps if s["kind"] in _DOCTRINE_STEPS]
    effects = {s["effect"] for s in steps}
    reasons: list[dict[str, Any]] = []
    for step in steps:
        reason = _reason(step, graph)
        if reason and reason.get("fact") in statuses:
            reason = {**reason, "label": statuses[reason["fact"]][1]}
        if reason and not any(r["text"] == reason["text"] for r in reasons):
            reasons.append(reason)
    questions: list[str] = []
    for step in steps:
        if step["effect"] != "open":
            continue
        for q in step.get("questions") or []:
            for fact in opens.get(q["id"]) or [condition_fact.get(q["id"], q["id"])]:
                if fact not in questions:
                    questions.append(fact)
    merits = f"merits:{form}"
    note = None

    def by_answer() -> tuple[str, str]:
        if merits in forced:
            return ("holds", "answered_for_claimant") if forced[merits] else ("fails", "answered_against_claimant")
        return "not_decided_here", "not_barred"

    if form == "estoppel" and terms.get("founder_waives_claims_on_outside_statements") == "yes":
        effects.add("bars")
        reasons.insert(0, {"text": "In the contract the Founder gave up any claim based on a statement or promise that "
                                   "is not in the written agreements.", "label": "contract term"})
    if "bars" in effects:
        verdict, basis = "fails", "barred"
        if form == "fraud_outside" and terms.get("fraud_carve_out") == "general":
            # The contract keeps liability for fraud in general. Whether that keeps this claim
            # alive despite the non-reliance statement is not something the rule decides.
            note = ("The Founder's non-reliance statement would bar this claim, but the contract also keeps "
                    "liability for fraud in general. Which of the two prevails is not decided here.")
            verdict, basis = by_answer()
            basis = "bar_in_doubt" if verdict == "not_decided_here" else basis
    elif "unsupported" in effects:
        verdict, basis = "fails", "not_made_out"
    elif questions:
        verdict, basis = "turns_on", "open_facts"
    elif spec["family"] == "contract":
        verdict, basis = "holds", "contract_on_established_facts"
    else:
        verdict, basis = by_answer()
    if verdict in ("holds", "turns_on") and spec["family"] == "contract":
        if form == "cause_repurchase" and days_open:
            questions.append("cure_days_sufficient")
        if amounts["open"]:
            questions.append(f"amount:{form}")
        if questions:
            verdict, basis = "turns_on", "open_facts"
    state, valued = verdict, claim
    if verdict == "holds" and amounts["undecided"]:
        # The claim holds; the part of the amount nobody else has confirmed is still to be decided.
        state = "amount_open"
        least = amounts["least"]
        valued = replace(claim, gross_damages_cents=least.get("cash_dollars", 0) * 100,
                         disputed_unvested_shares=least.get("unvested_shares", 0))
    figures = (valued.gross_damages_cents, valued.disputed_unvested_shares, valued.disputed_vested_shares)
    if spec["claim_type"] == "indemnity_breach_reimbursement" and verdict != "fails" and clause.indemnity_survival_days < NO_SURVIVAL_LIMIT_DAYS:
        note = (f"The contract requires written notice of this claim within {clause.indemnity_survival_days} days of "
                f"closing (today is day {ctx.days_since_closing}). Whether notice has been given was not checked.")
    return {
        **result, "verdict": verdict, "basis": basis, "state": state, "variant": variant if state == "holds" else None,
        "_key": (state, figures if state in ("holds", "amount_open") else (), variant if state == "holds" else None),
        "_clause": clause, "_valued": valued,
        "reasons": reasons if verdict == "fails" else [],
        "questions": questions if verdict == "turns_on" else [],
        "relied_on": [{"fact": e, "how": how} for e, (status, how) in statuses.items() if status == "stipulated"],
        "note": note, "engine_status": evaluation.status, "coverage": evaluation.coverage.get("level"),
        "_claim": claim, "_analysis": evaluation.analysis, "_ctx": ctx,
    }


# --------------------------------------------------------------------------------------------
# What a set of claims comes to
# --------------------------------------------------------------------------------------------
def _lean(ctx: CapTableAndDisputeContext, clause: ClausePacket, package: Any, loss_cents: int,
          cause_enforced: bool, lean_bin: str | None) -> dict[str, Any]:
    if not lean_bin:
        return {"run": False, "certified": False, "reason": "Lean was not run"}
    receipt = verify_settlement_with_lean(ctx, clause, package, cause_enforced, lean_bin, gross_indemnity_loss_cents=loss_cents)
    return {"run": True, "certified": bool(receipt["certified"]) and not receipt["axioms"],
            "reason": receipt["reason"], "proof_sha256": receipt["proof_sha256"],
            "model_sha256": receipt["model_sha256"]}


def settle(verdicts: list[dict[str, Any]], states: dict[str, str], ctx: CapTableAndDisputeContext,
           clause: ClausePacket, lean_bin: str | None, with_packages: bool = True) -> dict[str, Any]:
    """What the claims that hold come to, and separately a swap both sides might prefer.

    Neither side's cost of going on is used: a claim that fails earns nothing for being brought,
    and a claim that holds is not discounted for the cost of collecting it. Cash owed each way is
    set off first; what is then payable to the Founder is counted only up to the dispute escrow,
    which is the engine's cash limit, and a note says so when that limit bites.
    """
    counted = [v for v in verdicts if states.get(v["form"]) in ("holds", "amount_open")]
    evaluations = [admitted_evaluation(v["_valued"], v["_clause"], ctx, v["_analysis"]) for v in counted]
    outcome = expected_arbitration_outcome(ctx, clause, evaluations)
    notes: list[str] = []
    undecided = [{"name": v["name"], "claimant": v["claimant"]} for v in counted if states[v["form"]] == "amount_open"]
    for v, ev in zip(counted, evaluations):
        claim = v["_valued"]
        if claim.claim_type == "indemnity_breach_reimbursement" and ev.admitted_cash_cents < claim.gross_damages_cents:
            notes.append(f"{v['name']}: ${claim.gross_damages_cents // 100:,} comes to ${ev.admitted_cash_cents // 100:,} "
                         "under the contract's indemnity threshold and cap.")
        if claim.claim_type == "wrongful_termination_acceleration" and ev.admitted_unvested_shares < claim.disputed_unvested_shares:
            notes.append(f"{v['name']}: {claim.disputed_unvested_shares:,} shares are counted as {ev.admitted_unvested_shares:,} "
                         "under the contract's acceleration term and the agreed share count.")
        if claim.claim_type == "cause_repurchase_forfeiture" and ev.admitted_vested_shares < claim.disputed_vested_shares:
            notes.append(f"{v['name']}: {claim.disputed_vested_shares:,} shares are counted as {ev.admitted_vested_shares:,}, "
                         "the Founder's vested shares.")
        if v.get("variant") == "in_full" and states[v["form"]] == "holds":
            notes.append(f"{v['name']}: the contract's threshold and cap are not applied, because on these answers the "
                         "giver knew the representation was false.")
    # Cash each way before any limit: claims for money, plus the price of shares bought back.
    to_founder = sum(max(0, v["_valued"].gross_damages_cents) if ev.claim_type != "indemnity_breach_reimbursement"
                     else ev.admitted_cash_cents for v, ev in zip(counted, evaluations) if ev.claimant == "founder")
    to_founder += outcome.repurchased_vested_shares * ctx.repurchase_cost_per_share_cents
    from_founder = outcome.cash_to_company_cents
    net = to_founder - from_founder
    if net > ctx.company_escrow_cash_cents:
        notes.append(f"After set-off the Founder is owed ${net // 100:,}. Only the dispute escrow of "
                     f"${ctx.company_escrow_cash_cents // 100:,} is counted here; how the rest is paid is for the contract's "
                     "payment terms and is not worked out.")
        net = ctx.company_escrow_cash_cents
    owed = {
        "cash_to_founder_cents": to_founder, "cash_from_founder_cents": from_founder, "net_cash_to_founder_cents": net,
        "retained_vested_shares": outcome.retained_vested_shares,
        "repurchased_vested_shares": outcome.repurchased_vested_shares,
        "accelerated_unvested_shares": outcome.accelerated_unvested_shares,
    }
    result: dict[str, Any] = {"owed": owed, "owed_notes": notes, "amount_to_be_decided": undecided}
    if not with_packages or undecided:
        return result  # with an amount still to be decided there is no finished package to put forward
    package = build_conserved_package(ctx, net, outcome.retained_vested_shares, outcome.accelerated_unvested_shares, 0)
    loss = sum(v["_valued"].gross_damages_cents for v in counted if v["form"] == "indemnity")
    cause = any(v["form"] == "cause_repurchase" for v in counted)
    result["package"] = package.to_dict()
    result["lean"] = _lean(ctx, clause, package, loss, cause, lean_bin)
    result["swap"] = None
    solved = solve_zopa_and_pareto(ctx, clause, evaluations)
    if solved.cash_midpoint_package != package:
        notes.append("No swap is worked out for this outcome, because the escrow limit changes the starting point.")
    elif solved.recommended_package != package:
        result["swap"] = {
            "package": solved.recommended_package.to_dict(),
            "founder_gains_cents": solved.recommended_founder_utility_cents - solved.founder_batna_utility_cents,
            "investor_gains_cents": solved.recommended_investor_utility_cents - solved.investor_batna_utility_cents,
            "lean": _lean(ctx, clause, solved.recommended_package, loss, cause, lean_bin),
        }
    return result


# --------------------------------------------------------------------------------------------
# The whole dispute
# --------------------------------------------------------------------------------------------
def _question(qid: str, record: Record) -> dict[str, Any]:
    if qid.startswith("merits:"):
        name = FORMS[qid.split(":", 1)[1]]["name"]
        return {"id": qid, "state": "not_decided_here", "ask": "whoever decides the dispute", "mixed": True,
                "text": f"Does the rest of the claim \"{name}\" succeed (for example reliance and the amount)? "
                        "Nothing encoded defeats it, and the rest is not decided here."}
    if qid.startswith("amount:"):
        spec = FORMS[qid.split(":", 1)[1]]
        return {"id": qid, "state": "amount_not_agreed", "ask": OTHER[spec["claimant"]], "mixed": False,
                "text": f"Is the amount asked for \"{spec['name']}\" right? Only the side asking has given the figure."}
    if qid == "cure_days_sufficient":
        return {"id": qid, "state": "unanswered", "ask": "both", "mixed": False,
                "text": "Was the Founder given at least the number of days to cure that the contract requires?"}
    spec = FACTS.get(qid) or DERIVED[qid]
    state, ask = record.standing(spec.get("from", qid))
    return {"id": qid, "state": state, "ask": ask, "mixed": bool(spec.get("mixed")), "text": spec["ask"]}


def _flip(combo: tuple[bool, ...], i: int) -> tuple[bool, ...]:
    return combo[:i] + (not combo[i],) + combo[i + 1:]


def _ways(holding: set[tuple[bool, ...]], feasible: set[tuple[bool, ...]], indexes: list[int]) -> list[dict[int, bool]]:
    """The shortest sets of answers that are each enough for a claim to hold: a set qualifies only
    if the claim holds on every possible set of answers that agrees with it."""
    found: list[dict[int, bool]] = []
    for combo in sorted(holding, reverse=True):
        term = {i: combo[i] for i in indexes}
        for i in indexes:
            trial = {j: v for j, v in term.items() if j != i}
            if all(w in holding for w in feasible if all(w[j] == v for j, v in trial.items())):
                term = trial
        if term not in found:
            found.append(term)
    return [t for t in found if not any(o is not t and o.items() < t.items() for o in found)]


def build(dispute: Dispute, gathered: dict[str, Any], graph: RuleGraph | None = None,
          lean_bin: str | None = None) -> dict[str, Any]:
    """The full output for a dispute. `gathered` comes from `flow.intake.gather`."""
    graph = graph or load_rule_graph()
    # None means "use LEAN_BIN if it is set"; an empty string means "do not run Lean".
    lean_bin = os.environ.get("LEAN_BIN") if lean_bin is None else lean_bin
    if lean_bin and not Path(lean_bin).is_file():
        lean_bin = None
    items = gathered["items"]
    out: dict[str, Any] = {
        "flow_version": FLOW_VERSION, "dispute_id": dispute.dispute_id,
        "title": dispute.data.get("title", ""), "parties": dispute.data["parties"],
        "inputs_sha256": dispute.input_hashes(), "rule_graph_sha256": graph.graph_hash,
        "readers": gathered["readers"], "reader_notes": gathered["notes"],
        "status": "NEEDS_REVIEW", "needs": [], "contract_terms": {}, "contract_notes": [],
        "claims": [], "how_the_statements_were_read": {}, "open_questions": [], "questions_without_effect": [],
        "proposal": {"kind": "none"}, "not_handled": NOT_HANDLED, "decided_by_a_person": [], "question_texts": {},
    }
    for key, item in items.items():
        if item["basis"] == "review":
            out["decided_by_a_person"].append({"item": key, "value": item["value"], "by": item["decided_by"]})
        if key.startswith("contract/"):
            out["contract_terms"][key.split("/", 1)[1]] = {k: v for k, v in item.items() if k != "readers"}
    clause, terms, blocking, notes = contract_terms(dispute, items)
    out["contract_notes"] = notes
    out["needs"] += blocking
    raised: list[str] = []
    out["possibly_also_raised"] = []
    for form, spec in FORMS.items():
        if "derived_from" in spec:
            continue
        item = items[f"claim/{spec['claimant']}/{form}"]
        if item["basis"] == "unresolved":
            out["needs"].append(f"claim/{spec['claimant']}/{form}: {item['why']}")
        elif item["value"] == "yes":
            raised.append(form)
        elif item.get("found_by_one"):
            out["possibly_also_raised"].append({"name": spec["name"], "claimant": spec["claimant"],
                                                "quote": item["found_by_one"]["quote"]})
    raised += [form for form, spec in FORMS.items() if spec.get("derived_from") in raised
               and terms.get(spec.get("needs_contract_term")) == "yes"]
    if clause is None and blocking and "not governed by Delaware" in blocking[0]:
        out["status"] = "OUTSIDE_SCOPE"
        return out
    record = Record(items)
    for fact in FACTS:
        out["how_the_statements_were_read"][fact] = {
            source: {"position": record.position(fact, source), "basis": items[f"fact/{fact}/{source}"]["basis"],
                     "quote": items[f"fact/{fact}/{source}"].get("quote", "")}
            for source in ("agreed", "founder", "investor")
        }
    if out["needs"]:
        return out

    index = {eid: PrecedentEntry.from_dict(e) for eid, e in graph.cases.items()}

    def verdicts_for(forced: dict[str, bool]) -> list[dict[str, Any]]:
        return [evaluate_form(form, dispute, clause, terms, record, graph, index, forced) for form in raised]

    def keys_of(verdicts: list[dict[str, Any]]) -> dict[str, tuple] | None:
        """Which claims hold, and for what, once every question is answered; None if the answers
        contradict each other."""
        keys = {v["form"]: v["_key"] for v in verdicts}
        for form, spec in FORMS.items():
            if form in keys and keys.get(spec.get("derived_from"), ("",))[0] == "holds":
                keys[form] = ("not_needed", (), None)
        for a, b in EXCLUSIVE:
            if keys.get(a, ("",))[0] in ("holds", "amount_open") and keys.get(b, ("",))[0] in ("holds", "amount_open"):
                return None
        return keys

    base = verdicts_for({})
    out["claims"] = [{k: v for k, v in verdict.items() if not k.startswith("_")} for verdict in base]
    for a, b in EXCLUSIVE:
        both = [v for v in base if v["form"] in (a, b) and v["verdict"] == "holds"]
        if len(both) == 2:
            out["needs"].append(f"the record supports both \"{both[0]['name']}\" and \"{both[1]['name']}\", which cannot "
                                "both be right; the sides need to say which facts they stand by")
            return out
    countable = [v for v in base if v["verdict"] != "no_amount"]
    questions: list[str] = []
    for v in countable:
        for q in v["questions"]:
            if q not in questions:
                questions.append(q)
    for v in countable:
        if v["family"] == "doctrine" and v["verdict"] in ("turns_on", "not_decided_here"):
            questions.append(f"merits:{v['form']}")
    out["status"] = "COMPLETE"
    if not countable:
        out["proposal"] = {"kind": "nothing_claimed", "not_counted": [v["name"] for v in base]}
        return out
    if len(questions) > MAX_QUESTIONS:
        out["open_questions"] = [{**_question(q, record), "affects": []} for q in questions]
        out["status"] = "TOO_OPEN"
        out["proposal"] = {"kind": "none", "why": f"{len(questions)} questions are open; outcomes are worked out for at most {MAX_QUESTIONS}"}
        return out

    # Every way of answering the open questions, reduced to which claims hold. An answer can bring
    # a further question into play (a claim that failed on the contract's threshold revives if the
    # threshold is lifted, and then has questions of its own), so the list is grown until every
    # claim is settled on every set of answers.
    while True:
        worlds: dict[tuple[bool, ...], tuple[tuple, ...]] = {}
        more: list[str] = []
        for combo in itertools.product((True, False), repeat=len(questions)):
            verdicts = verdicts_for(dict(zip(questions, combo)))
            for v in verdicts:
                if v["verdict"] in ("holds", "fails", "no_amount"):
                    continue
                extra = list(v["questions"]) + ([f"merits:{v['form']}"] if v["family"] == "doctrine" else [])
                more += [q for q in extra if q not in questions and q not in more]
            if more:
                break
            keys = keys_of(verdicts)
            if keys is not None:
                worlds[combo] = tuple(keys[form] for form in raised)
        if not more:
            break
        questions += more
        if len(questions) > MAX_QUESTIONS:
            out["open_questions"] = [{**_question(q, record), "affects": []} for q in questions]
            out["status"] = "TOO_OPEN"
            out["proposal"] = {"kind": "none", "why": f"{len(questions)} questions are open; outcomes are worked out for at most {MAX_QUESTIONS}"}
            return out
    if not worlds:
        out["status"] = "NEEDS_REVIEW"
        out["needs"].append("no set of answers to the open questions is free of contradiction")
        return out

    position = {q: i for i, q in enumerate(questions)}
    # A question matters if changing its answer alone changes which claims hold. An answer that
    # would contradict a claim already established is not a real alternative.
    effective = [q for q in questions
                 if any(worlds.get(_flip(combo, position[q]), key) != key for combo, key in worlds.items())]
    out["questions_without_effect"] = [_question(q, record)["text"] for q in questions if q not in effective]
    out["question_texts"] = {q: _question(q, record)["text"] for q in questions}
    for q in effective:
        i = position[q]
        own = [form for slot, form in enumerate(raised)
               if any(worlds.get(_flip(combo, i), key)[slot] != key[slot] for combo, key in worlds.items())]
        out["open_questions"].append({**_question(q, record), "affects": own})

    # When each open claim holds, in terms of the answers that make the difference.
    for claim, v in zip(out["claims"], base):
        slot = raised.index(v["form"])
        if v["verdict"] == "fails" and any(key[slot][0] in ("holds", "amount_open") for key in worlds.values()):
            # It fails as things stand, but an answer to an open question would change that.
            claim.update(verdict="turns_on", basis="open_facts", reasons=[], questions=[
                q for q in effective if any(worlds.get(_flip(combo, position[q]), key)[slot] != key[slot] for combo, key in worlds.items())])
        elif v["verdict"] not in ("turns_on", "not_decided_here"):
            continue
        partners = [raised.index(b if a == v["form"] else a) for a, b in EXCLUSIVE
                    if v["form"] in (a, b) and (b if a == v["form"] else a) in raised]
        always = [i for i in partners if all(key[i][0] in ("holds", "amount_open") for key in worlds.values())]
        if always and all(key[slot][0] == "fails" for key in worlds.values()):
            claim.update(verdict="fails", basis="excluded_by_other_claim", questions=[], reasons=[{
                "text": f"It cannot hold together with \"{base[always[0]]['name']}\", whose facts are established.",
                "label": "follows from the other claim"}])
            continue
        wins = {combo for combo, key in worlds.items() if key[slot][0] == "holds"}
        terms_found = _ways(wins, set(worlds), [position[q] for q in effective])
        claim["holds_when"] = [{questions[i]: value for i, value in term.items()} for term in terms_found]

    outcomes: dict[tuple[tuple, ...], tuple[bool, ...]] = {}
    for combo, key in worlds.items():
        outcomes.setdefault(key, combo)
    with_packages = len(outcomes) <= MAX_OUTCOMES
    branches = []
    for key, combo in outcomes.items():
        forced = dict(zip(questions, combo))
        ctx, _ = _context(dispute, clause, record, forced)
        states = {form: k[0] for form, k in zip(raised, key)}
        labels = {form: k[0] + ("_in_full" if k[2] == "in_full" else "") for form, k in zip(raised, key)}
        branches.append({"claims": states, "labels": labels,
                         **settle(verdicts_for(forced), states, ctx, clause, lean_bin, with_packages)})
    # Largest amount to the Founder first; an outcome whose amount is still to be decided after the settled ones.
    branches.sort(key=lambda b: (bool(b["amount_to_be_decided"]), -b["owed"]["net_cash_to_founder_cents"]))
    varying = [form for i, form in enumerate(raised) if len({key[i] for key in outcomes}) > 1]
    for branch in branches:
        branch["when"] = {form: branch["labels"][form] for form in varying}

    def span(field: str) -> list[int]:
        values = [b["owed"][field] for b in branches]
        return [min(values), max(values)]

    out["proposal"] = {
        "kind": "single" if len(branches) == 1 else ("conditional" if with_packages else "range"),
        "branches": branches,
        "range": {f: span(f) for f in ("net_cash_to_founder_cents", "retained_vested_shares", "accelerated_unvested_shares")},
        "range_is_a_floor_somewhere": any(b["amount_to_be_decided"] for b in branches),
        "fee_shifting_term_in_contract": clause.calderbank_fee_shifting_enabled,
        "declared": dispute.data["declared"],
        "shares_in_play": bool(dispute.data["founder_employment_ended"]),
        "not_counted": [v["name"] for v in base if v["verdict"] == "no_amount"],
    }
    return out


__all__ = ["build", "contract_terms", "evaluate_form", "settle", "Record", "MAX_QUESTIONS", "MAX_OUTCOMES"]
