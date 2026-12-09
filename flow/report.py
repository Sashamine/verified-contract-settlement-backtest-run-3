"""The output of `flow.build.build` as a page a non-lawyer can read."""
from __future__ import annotations

from typing import Any

from flow.forms import CONTRACT_QUESTIONS, FACTS, FORMS, fact_text

_NAMES = {form: spec["name"] for form, spec in FORMS.items()}
_STATE = {
    "contested": "the two sides say opposite things",
    "unanswered": "one side has spoken to it and the other has not",
    "nobody_addresses": "neither statement addresses it",
    "readers_disagree": "the readers could not settle what a statement says",
    "not_decided_here": "nothing encoded defeats the claim; the rest is not decided here",
    "amount_not_agreed": "the figure is not in the agreed facts and the other side has not accepted it",
}
_WHEN = {"holds": "holds", "fails": "fails", "amount_open": "holds, with the amount still to be decided",
         "holds_in_full": "holds in full, without the contract's threshold and cap",
         "not_needed": "is not needed", "no_amount": "is not counted"}
_SIDE = {"founder": "the Founder", "investor": "the Investor side"}


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}${cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")


def _figures(amounts: dict[str, int]) -> str:
    parts = []
    if amounts.get("cash_dollars"):
        parts.append(money(amounts["cash_dollars"] * 100))
    if amounts.get("unvested_shares"):
        parts.append(f"{amounts['unvested_shares']:,} unvested shares")
    if amounts.get("vested_shares"):
        parts.append(f"{amounts['vested_shares']:,} vested shares")
    return ", ".join(parts) or "no figure given"


def _question_text(output: dict[str, Any], qid: str) -> str:
    return next((q["text"] for q in output["open_questions"] if q["id"] == qid), output["question_texts"].get(qid, qid))


def _defence_lines(output: dict[str, Any], claim: dict[str, Any]) -> list[str]:
    """The same claim seen from the side it is brought against: what defeats it, if anything."""
    lines = [f"**{claim['name']}**. Asks: {_figures(claim['asked'])}."]
    verdict = claim["verdict"]
    if verdict == "fails":
        lines.append("- Defence found. The claim fails:")
        lines += [f"  - {r['text']} [{r['label']}" + (f": {r['authority']}" if r.get("authority") else "") + "]"
                  for r in claim["reasons"]]
    elif verdict == "holds":
        lines.append("- No defence found among the contract terms checked, the established facts and the encoded rules.")
    elif verdict == "no_amount":
        lines.append("- Not counted: no figure was given.")
    else:
        lines.append("- No defence is established yet. It depends on the open questions listed for this claim.")
    return lines + [""]


def _claim_lines(output: dict[str, Any], claim: dict[str, Any], as_defence: bool) -> list[str]:
    if as_defence:
        return _defence_lines(output, claim)
    built = " (added by the flow as a fallback; the statement need not have asked for it)" if claim["built_by_the_flow"] else ""
    lines = [f"**{claim['name']}**{built}. Asks: {_figures(claim['asked'])}."]
    verdict = claim["verdict"]
    if verdict == "fails":
        lines.append("- Defence found. The claim fails:" if as_defence else "- Fails:")
        lines += [f"  - {r['text']} [{r['label']}" + (f": {r['authority']}" if r.get("authority") else "") + "]"
                  for r in claim["reasons"]]
    elif verdict == "holds":
        if as_defence:
            lines.append("- No defence found among the contract terms checked, the established facts and the encoded rules.")
        else:
            lines.append(f"- On the facts established and the contract terms checked, the contract gives {_SIDE[claim['claimant']]} "
                         "this. Conditions the contract attaches to payment, such as a release, and defences outside "
                         "the terms checked were not looked at.")
        for item in claim["relied_on"]:
            lines.append(f"  - Relies on: {fact_text(item['fact'])} [{item['how']}]")
    elif verdict == "turns_on":
        lines.append("- Not settled. Open:")
        lines += [f"  - {_question_text(output, q)}" for q in claim["questions"]]
    elif verdict == "no_amount":
        lines.append(f"- The statement makes this complaint but gives no figure the readers could settle. Ask "
                     f"{_SIDE[claim['claimant']]} for the amount. It is not counted below.")
    else:
        lines.append("- Not defeated by anything encoded. Whether it succeeds is not decided here "
                     "(the rule graph holds only what can defeat this kind of claim).")
    if claim.get("note"):
        lines.append(f"- {claim['note']}")
    for way in claim.get("holds_when", []):
        parts = [f"{'YES' if value else 'NO'} to \"{_question_text(output, q)}\"" for q, value in way.items()]
        if parts:
            lines.append("- It holds if: " + "; ".join(parts))
    for note in claim["amount_notes"]:
        lines.append(f"- Amount: {note}.")
    for gap in claim["known_gaps"]:
        lines.append(f"- Known limit: {gap}")
    return lines + [""]


def _package_lines(package: dict[str, int], shares_in_play: bool) -> list[str]:
    lines = []
    if package["cash_company_to_founder_cents"]:
        lines.append(f"- The Founder is paid {money(package['cash_company_to_founder_cents'])}.")
    if package["cash_founder_to_company_cents"]:
        lines.append(f"- The Founder pays {money(package['cash_founder_to_company_cents'])}.")
    if not (package["cash_company_to_founder_cents"] or package["cash_founder_to_company_cents"]):
        lines.append("- No cash changes hands.")
    if shares_in_play:
        lines.append(f"- Vested shares: the Founder keeps {package['founder_vested_shares_retained']:,}; "
                     f"the Company buys back {package['founder_vested_shares_repurchased']:,}.")
        lines.append(f"- Unvested shares: {package['founder_unvested_shares_accelerated']:,} vest now; "
                     f"{package['founder_unvested_shares_forfeited']:,} return to the Company.")
    else:
        lines.append("- The Founder's shares are not affected: the Founder's employment has not ended.")
    if package.get("warrant_extension_months"):
        lines.append(f"- The Founder's warrant is extended by {package['warrant_extension_months']} months.")
    return lines


def _lean_line(lean: dict[str, Any]) -> str:
    if lean["certified"]:
        return f"Share counts, cash limits and indemnity limits: checked in Lean. [proof {lean['proof_sha256'][:12]}]"
    if lean["run"]:
        return f"Lean did NOT certify this: {lean['reason']}"
    return "The arithmetic was not checked in Lean in this run."


def _branch_lines(output: dict[str, Any], branch: dict[str, Any]) -> list[str]:
    proposal = output["proposal"]
    in_play = proposal["shares_in_play"]
    owed = branch["owed"]
    net = owed["net_cash_to_founder_cents"]
    pending = branch["amount_to_be_decided"]
    cash = (f"the Founder receives {money(net)} net" if net >= 0 else f"the Founder pays {money(-net)} net")
    cash += f" ({money(owed['cash_to_founder_cents'])} to the Founder, {money(owed['cash_from_founder_cents'])} from the Founder)"
    shares = (f"; the Founder keeps {owed['retained_vested_shares']:,} vested shares and "
              f"{owed['accelerated_unvested_shares']:,} unvested shares vest") if in_play else ""
    lead = "Leaving out the part still to be decided, the claims that hold come to" if pending else "What the claims that hold come to"
    lines = [f"{lead}: {cash}{shares}. [worked out from the contract terms]", ""]
    if pending:
        who = "; ".join(f"\"{p['name']}\" (claimed by {_SIDE[p['claimant']]})" for p in pending)
        lines += ["This is not a final figure. On these answers the following hold, but part of the amount asked has not been "
                  f"agreed or accepted and is still to be decided: {who}. Whatever is decided moves the figure in that "
                  "side's favour, subject to any threshold or cap in the contract.", ""]
    if branch["owed_notes"]:
        lines += [f"- Note: {note}" for note in branch["owed_notes"]] + [""]
    if "package" not in branch:
        return lines
    lines += ["As a package:", ""] + _package_lines(branch["package"], in_play) + ["", _lean_line(branch["lean"]), ""]
    swap = branch["swap"]
    if swap:
        declared = proposal["declared"]
        lines += [
            "An optional swap. The Founder says a share is worth "
            f"{money(declared['founder']['share_value_cents'])} to the Founder and the Investor says "
            f"{money(declared['investor']['share_cost_cents'])}. On those figures both would do better with:", "",
        ] + _package_lines(swap["package"], in_play) + [
            "",
            f"Against the package above, the Founder would gain {money(swap['founder_gains_cents'])} and the Investor "
            f"{money(swap['investor_gains_cents'])}. [depends on values each side declared; not checked]",
            "The price in this swap comes entirely from the declared values, so a side that misstates its value "
            "moves the price in its own favour. Treat it as a starting point for a trade, not as what is owed.",
            "If the Company buys shares in a swap, that needs the Company's approvals and must respect the limits "
            "on a company buying its own shares (8 Del. C. Section 160). Not checked.",
            _lean_line(swap["lean"]), "",
        ]
    return lines


def render(output: dict[str, Any]) -> str:
    founder, investor = output["parties"]["founder"], output["parties"]["investor"]
    readers = {role: sorted(r) for role, r in output["readers"].items()}
    lines = [
        f"# {output.get('title') or output['dispute_id']}", "",
        "> This is not legal advice and not a prediction of what an arbitrator or a court would do. It is a "
        "non-binding starting point for the two sides, built only from the contract, the agreed facts and the "
        "two statements. It is not a settlement agreement and not a mediator's proposal.", "",
        f"Founder: {founder.rstrip('.')}. Investor side: {investor.rstrip('.')}.",
        f"Contract read by vendors: {', '.join(readers['contract']) or 'none'}. "
        f"Statements read by vendors: {', '.join(readers['statements']) or 'none'}.", "",
    ]
    if output["decided_by_a_person"]:
        lines += ["Settled by a named person where the readers differed:", ""]
        lines += [f"- {d['item']}: {d['value']} (decided by {d['by']})" for d in output["decided_by_a_person"]] + [""]
    status = output["status"]
    if status == "NEEDS_REVIEW":
        lines += ["## Not finished: a person has to settle these first", ""]
        lines += [f"- {need}" for need in output["needs"]]
        lines += ["", "Nothing below this line was worked out. A named person can settle a contract term or whether a "
                      "complaint is made, where at least two readers answered and they differ, in `review.json` "
                      "with a passage from the text. Then run the build again.", ""]
    elif status == "OUTSIDE_SCOPE":
        lines += ["## Outside what this covers", ""] + [f"- {need}" for need in output["needs"]] + [""]
    if output["contract_terms"]:
        lines += ["## The contract, as read", "", "| Term | Answer | Basis |", "| :-- | :-- | :-- |"]
        for qid, term in output["contract_terms"].items():
            if term["basis"] == "readers_agree":
                basis = f"{len(term['agreed_by'])} vendors agree"
            elif term["basis"] == "review":
                basis = f"decided by {term['decided_by']}"
            else:
                basis = f"NOT SETTLED: {term['why']}"
            value = "" if term["value"] is None else term["value"]
            lines.append(f"| {CONTRACT_QUESTIONS[qid]['ask'].split('.')[0].split(':')[0]} | {value} | {basis} |")
        lines += [""] + [f"- {note}" for note in output["contract_notes"]] + [""]
    if status in ("NEEDS_REVIEW", "OUTSIDE_SCOPE") and not output["claims"]:
        return "\n".join(lines).rstrip() + "\n"

    for party, name in (("founder", "The Founder's case"), ("investor", "The Investor's case")):
        mine = [c for c in output["claims"] if c["claimant"] == party]
        theirs = [c for c in output["claims"] if c["claimant"] != party]
        lines += [f"## {name}", "", "### Claims it brings", ""]
        for claim in mine:
            lines += _claim_lines(output, claim, as_defence=False)
        if not mine:
            lines += ["None of the kinds of claim handled here.", ""]
        lines += ["### Its answer to the other side's claims", ""]
        for claim in theirs:
            lines += _claim_lines(output, claim, as_defence=True)
        if not theirs:
            lines += ["The other side brings none of the kinds of claim handled here.", ""]

    if output.get("possibly_also_raised"):
        lines += ["## Possibly also raised", "",
                  "One reader of three took a statement to make these complaints as well. They are not counted. "
                  "The side concerned can say whether it means to make them.", ""]
        lines += [f"- {_SIDE[p['claimant']].capitalize()}: {p['name']}. "
                  + (f"Passage: \"{p['quote']}\"" if p["quote"] else "The reader's passage could not be found in the statement.")
                  for p in output["possibly_also_raised"]] + [""]
    if output["open_questions"]:
        lines += ["## Still open", "", "| Question | Why it is open | Who to ask | Claims affected |", "| :-- | :-- | :-- | :-- |"]
        for q in output["open_questions"]:
            text = q["text"] + (" (partly a question of what the contract means)" if q["mixed"] and not q["id"].startswith("merits:") else "")
            lines.append(f"| {text} | {_STATE.get(q['state'], q['state'])} | {q['ask']} | "
                         f"{', '.join(_NAMES[f] for f in q['affects'])} |")
        lines.append("")
    if output["questions_without_effect"]:
        lines += ["Also unanswered, but the result does not depend on them:", ""]
        lines += [f"- {text}" for text in output["questions_without_effect"]] + [""]

    proposal = output["proposal"]
    lines += ["## What the claims come to", ""]
    kind = proposal["kind"]
    if kind == "single":
        lines += ["Nothing the result depends on is open, so there is one outcome.", ""]
        lines += _branch_lines(output, proposal["branches"][0])
        costs = proposal["declared"]
        lines += [f"Settling on these terms would also save each side the cost of going on, which the Founder puts at "
                  f"{money(costs['founder']['arbitration_cost_cents'])} and the Investor at "
                  f"{money(costs['investor']['arbitration_cost_cents'])}. [declared; not checked]", ""]
    elif kind in ("conditional", "range"):
        low, high = proposal["range"]["net_cash_to_founder_cents"]
        lines += [
            f"The result depends on the open questions above. There are {len(proposal['branches'])} distinct outcomes. "
            "The sides could put them in a separate signed settlement agreement and leave only the open questions to "
            "be decided. This report is not that agreement.", "",
            f"Across the outcomes, net cash to the Founder runs from {money(low)} to {money(high)} "
            "(a negative figure means the Founder pays)"
            + ("; where part of an amount is still to be decided, that part is left out." if proposal["range_is_a_floor_somewhere"] else "."), "",
        ]
        for i, branch in enumerate(proposal["branches"], 1):
            when = "; ".join(f"\"{_NAMES[form]}\" {_WHEN[state]}" for form, state in branch["when"].items())
            lines += [f"### Outcome {i}", "", f"If {when}:", ""] + _branch_lines(output, branch)
    elif kind == "nothing_claimed":
        lines += ["Neither statement makes a claim of a kind handled here with a figure, so there is nothing to work out.", ""]
    else:
        lines += [f"Not worked out: {proposal.get('why', '')}. Getting each side to answer the questions "
                  "listed above is the next step.", ""]
    for name in proposal.get("not_counted", []):
        lines += [f"Not counted, because no figure was given: {name}.", ""]
    if proposal.get("fee_shifting_term_in_contract"):
        lines += ["The contract has a term that can shift fees onto a side that rejects a settlement proposal. Whether it "
                  "applies depends on that term's own conditions, for example who made the proposal. This report is not "
                  "such a proposal unless those conditions are met.", ""]

    lines += [
        "## What the labels mean", "",
        "- **encoded rule; quotation verified**: a rule in the rule graph, tied to a court's holding whose saved text "
        "was re-checked in this run. No lawyer has reviewed the rules, and later cases have not been checked.",
        "- **contract term**: read from the contract by models from several vendors that gave the same answer with a "
        "matching passage, or decided by a named person where they differed.",
        "- **in the agreed facts / both sides say so / conceded in the other side's statement**: how a fact came to "
        "count as established. A side that thinks it was misread can check the passages below.",
        "- **declared; not checked**: a number a side gave about itself.",
        "- **checked in Lean**: the package's arithmetic (shares add up, cash and indemnity limits hold) was proved for "
        "this package. It says nothing about the law or the facts.", "",
        "## Not handled", "",
    ] + [f"- {item}" for item in output["not_handled"]] + [
        "", "## How each statement was read", "",
        "| Fact | Agreed facts | Founder | Investor |", "| :-- | :-- | :-- | :-- |",
    ]
    for fact, per in output["how_the_statements_were_read"].items():
        cells = []
        for source in ("agreed", "founder", "investor"):
            position = per[source]["position"]
            quote = per[source]["quote"].replace("|", "/").replace("\n", " ")
            cells.append("not settled by the readers" if position is None else position + (f": \"{quote}\"" if quote else ""))
        lines.append(f"| {FACTS[fact]['ask']} | " + " | ".join(cells) + " |")
    if output["reader_notes"]:
        lines += ["", "## Notes on the reads", ""] + [f"- {note}" for note in output["reader_notes"]]
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["render", "money"]
