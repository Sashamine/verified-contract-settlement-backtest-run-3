"""The fixed checklists of the flow: what is asked about a contract, what is asked about the two
statements, and how each kind of claim is handed to the engine.

Everything a model is asked is listed here, so the questions are the same for every dispute and
do not depend on anything a model said earlier. Nothing here states law: the law is the rule graph
(`rules/LEGAL_RULES.json`). The fact elements marked `source: "flow"` are the builders' reading of
what the claim needs under this kind of contract and are not tied to any holding.
"""
from __future__ import annotations

PARTIES = ("founder", "investor")
MIN_AGREE = 2  # readers from at least this many vendors must agree, and none may differ
# "Not there" cannot be backed by a passage. For a contract term or a complaint, where a wrong
# "not there" can unlock or erase a claim, it takes this many vendors (or a named person).
MIN_AGREE_ABSENT = 3

# --------------------------------------------------------------------------------------------
# Contract checklist. kind: yes_no | integer | dollars | choice
# --------------------------------------------------------------------------------------------
_NON_RELIANCE = (
    "A clause in which {who} states that {who} did not rely on any statement or promise outside the "
    "written agreements, or acknowledges that no such statement or promise was made. An 'entire "
    "agreement' clause alone is not enough, and a clause in which only the other side says this is "
    "not enough. A clause in which each party says it counts for both."
)

CONTRACT_QUESTIONS: dict[str, dict] = {
    "governing_law_delaware": {"kind": "yes_no", "ask": "The contract says Delaware law governs it."},
    "settlement_period_days": {
        "kind": "integer",
        "ask": "Number of days of settlement talks or mediation that must run before either side may "
               "start arbitration or a lawsuit. 0 if the contract has no such period.",
    },
    "settlement_talks_confidential": {
        "kind": "yes_no",
        "ask": "The contract makes what is said in that settlement period confidential or unusable "
               "later as evidence (for example by referring to Rule 408).",
    },
    "cause_needs_written_notice_and_cure": {
        "kind": "yes_no",
        "ask": "Before the Company may terminate the Founder for Cause, the contract requires a "
               "written notice and a chance to cure.",
    },
    "cure_period_days": {"kind": "integer", "ask": "Number of days the Founder is given to cure. 0 if none."},
    "defective_cause_termination_is_without_cause": {
        "kind": "yes_no",
        "ask": "The contract says a termination for Cause that does not meet its notice-and-cure "
               "conditions counts as a termination without Cause.",
    },
    "protected_period_months_after_change_of_control": {
        "kind": "integer",
        "ask": "Number of months after a change of control during which a termination without Cause "
               "triggers faster vesting or severance. 0 if the contract has no such period.",
    },
    "founder_disclaims_reliance": {"kind": "yes_no", "ask": _NON_RELIANCE.format(who="the Founder")},
    "investor_disclaims_reliance": {
        "kind": "yes_no", "ask": _NON_RELIANCE.format(who="the Investors or the Company")},
    "fraud_carve_out": {
        "kind": "choice", "choices": ["written_representations_only", "general", "none"],
        "ask": "A clause that keeps a party liable for fraud despite the contract's limits: "
               "'written_representations_only' if it keeps liability only for misrepresentations set "
               "out in the written agreements; 'general' if it keeps liability for fraud in general; "
               "'none' if there is no such clause.",
    },
    "founder_waives_claims_on_outside_statements": {
        "kind": "yes_no",
        "ask": "A clause in which the Founder (or each party) gives up or releases any claim based on a "
               "statement or promise that is not in the written agreements.",
    },
    "integration_clause": {
        "kind": "yes_no",
        "ask": "An 'entire agreement' clause: the written agreements are the whole deal and replace "
               "earlier agreements, understandings or term sheets.",
    },
    "company_repurchase_right": {
        "kind": "yes_no",
        "ask": "The contract gives the Company an express right to buy back (repurchase or call) the "
               "Founder's shares.",
    },
    "acceleration_percent": {
        "kind": "integer",
        "ask": "Percentage (0 to 100) of the Founder's unvested shares that vest if a change of "
               "control is followed by a termination without Cause. 0 if the contract has no such term.",
    },
    "indemnity_basket_type": {
        "kind": "choice", "choices": ["deductible", "tipping", "none"],
        "ask": "How the indemnity threshold works: 'deductible' (only losses above the amount are "
               "paid), 'tipping' (once losses pass the amount, all of them are paid), or 'none'.",
    },
    "indemnity_basket_dollars": {"kind": "dollars", "ask": "The indemnity threshold in whole US dollars. 0 if none."},
    "indemnity_cap_dollars": {"kind": "dollars", "ask": "The most one party can owe as indemnity, in whole US dollars. 0 if no cap is stated."},
    "indemnity_survival_days": {
        "kind": "integer",
        "ask": "Number of days after closing during which an indemnity claim may be made. 0 if not stated.",
    },
    "indemnity_runs_to_founder": {
        "kind": "yes_no",
        "ask": "The contract's indemnity also runs in the Founder's favour: the Investors or the "
               "Company must pay the Founder for losses caused by their own untrue representations.",
    },
    "known_falsity_removes_limits": {
        "kind": "yes_no",
        "ask": "The contract says its indemnity threshold and cap do not apply where the party that "
               "gave a representation knew it was false.",
    },
    "fee_shifting_on_rejected_proposal": {
        "kind": "yes_no",
        "ask": "A party that rejects a settlement proposal and then does worse must pay the other "
               "side's costs or fees.",
    },
    "fee_shifting_margin_percent": {
        "kind": "integer",
        "ask": "The margin, in percent, by which the later result must be worse than the rejected "
               "proposal before fees shift. 0 if none or not stated.",
    },
}

# --------------------------------------------------------------------------------------------
# Facts each side may speak to. source: the pinned holding the element comes from, or "flow".
# --------------------------------------------------------------------------------------------
FACTS: dict[str, dict] = {
    "change_of_control": {"source": "flow", "ask": "A change of control of the Company happened."},
    "company_ended_employment": {"source": "flow", "ask": "The Company ended the Founder's employment."},
    "termination_in_protected_period": {
        "source": "flow", "mixed": True,
        "ask": "The Founder's employment ended within the protected period the contract sets around a "
               "change of control.",
    },
    "termination_was_for_cause": {
        "source": "flow", "mixed": True,
        "ask": "The Company ended the Founder's employment for Cause.",
    },
    "severance": {
        "source": "flow",
        "ask": "A signed separation schedule, or the contract itself, fixes the cash severance and "
               "the number of shares that vest on such a termination.",
    },
    "written_notice_of_default": {
        "source": "kuratle-2013-h1-notice-and-cure",
        "ask": "Before the termination the Company gave the Founder a written notice of default.",
    },
    "specific_identification_of_default": {
        "source": "kuratle-2013-h1-notice-and-cure",
        "ask": "That notice identified the specific acts or omissions said to be Cause.",
    },
    "cure_period_elapsed_without_cure": {
        "source": "kuratle-2013-h1-notice-and-cure",
        "ask": "The cure period the contract allows passed without the Founder curing the default.",
    },
    "cause_existed": {
        "source": "flow", "mixed": True,
        "ask": "The Founder did, or failed to do, things that count as Cause under the contract.",
    },
    "contractual_warranty_breach": {
        "source": "flow",
        "ask": "A representation or warranty the Founder gave in the written agreements was untrue.",
    },
    "loss_incurred": {
        "source": "flow",
        "ask": "The Company or the Investors suffered a loss because of that untrue representation "
               "or warranty.",
    },
    "false_representation_within_contract": {
        "source": "abry-2006-h2-intentional-contractual-fraud",
        "ask": "A representation the Investors or the Company gave to the Founder in the written "
               "agreements was false.",
    },
    "seller_knew_falsity_or_seller_itself_lied": {
        "source": "abry-2006-h2-intentional-contractual-fraud",
        "ask": "The side that gave that representation knew it was false when it was given.",
    },
    "founder_loss_incurred": {
        "source": "flow",
        "ask": "The Founder suffered a loss because that representation was false.",
    },
    "right_exercised_per_terms": {
        "source": "nemec-2010-h1-express-right", "mixed": True,
        "ask": "The Company used its share repurchase right in the way and within the time the "
               "contract requires (for example by written notice and payment).",
    },
    "contract_valid_and_binding": {
        "source": "siga-2013-h1-integrated-contract-bars-estoppel", "mixed": True,
        "ask": "The written agreement is valid and binding on the parties. A side that asks for the "
               "agreement to be undone or set aside denies this.",
    },
    "contract_covers_promise": {
        "source": "siga-2013-h1-integrated-contract-bars-estoppel", "mixed": True,
        "ask": "The written agreement deals with the subject of the promise the Founder says was "
               "made before signing.",
    },
}

# Numbers each text may state. For an amount, the claimant's figure is what it asks for, the agreed
# facts' figure is what is fixed, and the other side's figure is what it accepts is due.
NUMBERS: dict[str, dict] = {
    "cure_days_afforded": {
        "ask": "Number of days the Founder was actually given to cure after a written notice of "
               "default. 0 if no written notice was given or no time was given.",
    },
    "days_from_change_of_control_to_termination": {
        "ask": "Number of days from the change of control to the end of the Founder's employment, counted "
               "from the dates that text gives. null if it does not give both, or if the employment ended first.",
    },
    "acceleration.cash_dollars": {"ask": "Cash severance due after a change of control and a termination without Cause, in whole US dollars."},
    "acceleration.unvested_shares": {"ask": "Number of the Founder's unvested shares that vest on such a termination."},
    "fraud_outside.cash_dollars": {"ask": "Money due to the Founder for being misled by a statement that is not in the signed agreements, in whole US dollars."},
    "fraud_inside.cash_dollars": {"ask": "Money due to the Founder because a representation in the signed agreements was false, in whole US dollars."},
    "implied_covenant.cash_dollars": {"ask": "Money due to the Founder for unfair use of the share repurchase right, in whole US dollars."},
    "estoppel.cash_dollars": {"ask": "Money due to the Founder for relying on a promise made before signing, in whole US dollars."},
    "cause_repurchase.vested_shares": {"ask": "Number of the Founder's vested shares the Company may buy back after a termination for Cause."},
    "indemnity.cash_dollars": {"ask": "Loss due from the Founder to the Company or the Investors for an untrue warranty, in whole US dollars, before any threshold or cap."},
}

# --------------------------------------------------------------------------------------------
# Kinds of claim. family "contract": the engine's answer on agreed facts is the contract's own
# answer. family "doctrine": the engine knows only what can defeat the claim; when nothing does,
# whether the claim succeeds is not decided here.
# --------------------------------------------------------------------------------------------
FORMS: dict[str, dict] = {
    "acceleration": {
        "name": "Severance and faster vesting after a change of control",
        "claimant": "founder", "claim_type": "wrongful_termination_acceleration", "family": "contract",
        "complaint": "The Founder says a change of control was followed by a termination without "
                     "Cause, and asks for severance and/or faster vesting of unvested shares.",
        "elements": ["change_of_control", "company_ended_employment", "termination_in_protected_period",
                     "termination_not_for_cause", "severance"],
        "amounts": ["cash_dollars", "unvested_shares"],
    },
    "fraud_outside": {
        "name": "Misled by a statement that is not in the signed agreements",
        "claimant": "founder", "claim_type": "extra_contractual_fraud", "family": "doctrine",
        "complaint": "The Founder says he or she was misled by a statement or promise that is not "
                     "written in the signed agreements (a call, a meeting, a term sheet, a deck) and "
                     "asks for money because of it.",
        "elements": [],
        "amounts": ["cash_dollars"],
    },
    "fraud_inside": {
        "name": "A representation in the signed agreements was false",
        "claimant": "founder", "claim_type": "intentional_contractual_fraud", "family": "doctrine",
        "complaint": "The Founder says a representation written in the signed agreements was false "
                     "and asks for money because of it.",
        "elements": ["false_representation_within_contract", "seller_knew_falsity_or_seller_itself_lied"],
        "amounts": ["cash_dollars"],
    },
    "implied_covenant": {
        "name": "The share repurchase right was used unfairly",
        "claimant": "founder", "claim_type": "implied_covenant_override_express_right", "family": "doctrine",
        "complaint": "The Founder says the Company used its share repurchase right unfairly or in bad "
                     "faith (for example by timing it), although the contract gives the Company that "
                     "right, and asks for money because of it.",
        "elements": [],
        "bar_conditions": {"express_contractual_right_exercised_per_terms": "right_exercised_per_terms"},
        "amounts": ["cash_dollars"],
    },
    "estoppel": {
        "name": "A promise made before signing was not kept",
        "claimant": "founder", "claim_type": "pre_signing_term_sheet_promise", "family": "doctrine",
        "complaint": "The Founder asks to be paid for relying on a promise made before signing (for "
                     "example in a term sheet) that the other side did not keep.",
        "elements": [],
        "bar_conditions": {
            "fully_integrated_enforceable_contract": "contract_valid_and_binding",
            "contract_governs_the_promise_at_issue": "contract_covers_promise",
        },
        "amounts": ["cash_dollars"],
    },
    "cause_repurchase": {
        "name": "Buy-back of vested shares after a termination for Cause",
        "claimant": "investor", "claim_type": "cause_repurchase_forfeiture", "family": "contract",
        "complaint": "The Company or the Investors say the Founder was terminated for Cause and ask to "
                     "buy back vested shares at the original price.",
        "elements": ["written_notice_of_default", "specific_identification_of_default",
                     "cure_period_elapsed_without_cure", "cause_existed", "right_exercised_per_terms"],
        "notice_elements": ["written_notice_of_default", "specific_identification_of_default",
                            "cure_period_elapsed_without_cure"],
        "amounts": ["vested_shares"],
    },
    "indemnity": {
        "name": "Repayment of a loss from an untrue warranty",
        "claimant": "investor", "claim_type": "indemnity_breach_reimbursement", "family": "contract",
        "complaint": "The Company or the Investors ask the Founder to pay for a loss caused by an "
                     "untrue representation or warranty the Founder gave in the agreements.",
        "elements": ["contractual_warranty_breach", "loss_incurred"],
        "amounts": ["cash_dollars"],
    },
    # Not on the checklist. Built by the flow whenever "fraud_inside" is raised: if the false
    # representation is shown but the fraud claim does not succeed, the contract's own indemnity
    # for an untrue representation may still apply, with its threshold and cap.
    "warranty_fallback": {
        "name": "Repayment under the contract's indemnity for an untrue representation",
        "claimant": "founder", "claim_type": "indemnity_breach_reimbursement", "family": "contract",
        "derived_from": "fraud_inside", "needs_contract_term": "indemnity_runs_to_founder",
        "complaint": "", "elements": ["false_representation_within_contract", "founder_loss_incurred"],
        "amounts": ["cash_dollars"],
    },
}

# Elements the flow works out instead of asking the readers for a conclusion. "from" names the
# fact whose positions are used when the contract and the agreed facts do not settle it.
DERIVED: dict[str, dict] = {
    "termination_not_for_cause": {
        "mixed": True, "from": "termination_was_for_cause",
        "ask": "The Founder's employment was ended otherwise than by a valid termination for Cause.",
    },
}


def fact_text(element: str) -> str:
    return (FACTS.get(element) or DERIVED[element])["ask"]


# Claims that cannot both hold: one needs a termination that was not a valid termination for
# Cause, the other needs one that was.
EXCLUSIVE = [("acceleration", "cause_repurchase")]
# Claims that only arise once the Founder's employment has ended.
NEEDS_SEPARATION = ("acceleration", "cause_repurchase")

# How a rule's effect is put to a reader. The rule itself, and the holding it cites, are in
# rules/LEGAL_RULES.json; these sentences add nothing to it.
RULE_IN_WORDS = {
    "R1_ANTI_RELIANCE_BAR": "In the contract the Founder stated that the Founder did not rely on anything "
                            "outside the written agreements. That statement bars a fraud claim by the "
                            "Founder based on something said outside them.",
    "R2_EXPRESS_RIGHT_BAR": "The contract gives the Company an express right, and the right was used "
                            "according to its terms. The implied duty of good faith cannot be used to "
                            "take that right away.",
    "R3_INTEGRATION_BAR": "A complete written contract that is valid and binding deals with the subject "
                          "of the promise, so a claim based on relying on an earlier promise is not available.",
    "R7_NOTICE_AND_CURE": "The contract requires written notice and a chance to cure before a termination "
                          "for Cause, and that was not done.",
}

# Places where the engine's rule is known to be narrower or wider than Delaware practice. Shown
# next to any claim of that form; they never change a result. See backtest/PROTOCOL.md.
KNOWN_GAPS: dict[str, list[str]] = {
    "fraud_outside": [
        "The rule covers a claimant who gave its own non-reliance statement. Fraud by silence or "
        "concealment is treated the same way here, and courts do not always do so.",
    ],
    "implied_covenant": [
        "The rule treats any express right used according to its terms as the end of the matter. "
        "Where the contract leaves the right to one side's discretion and bad faith is alleged, "
        "Delaware decisions go both ways.",
    ],
    "estoppel": [
        "A clause giving up claims based on outside statements is applied as written. Whether it can be "
        "avoided, for example because of fraud in the contract itself, is not examined.",
        "The rule asks for a fully integrated contract and a promise made before signing. Delaware "
        "courts also refuse this claim where any enforceable contract governs the promise, so the "
        "rule can miss a bar a court would apply.",
    ],
    "fraud_inside": [
        "The rule asks whether the giver knew the representation was false. Where a contract does not "
        "limit fraud claims to that, recklessness can be enough, and the rule here would be too strict.",
    ],
    "indemnity": [
        "Exceptions in a disclosure schedule and how the loss is measured are not examined.",
        "The time limit is tested against today's date. A claim noticed in time but pursued after the "
        "limit would be treated here as too late.",
    ],
    "warranty_fallback": [
        "Built by the flow from the fraud complaint; the Founder's statement need not have asked for "
        "it. It assumes the same loss as the fraud claim, so it counts only where the fraud claim "
        "does not succeed.",
    ],
    "acceleration": [
        "Shares that vest on milestones instead of time, and any release the contract requires "
        "before severance is paid, are not examined.",
        "A resignation for Good Reason, and a termination shortly before a change of control, are not handled.",
        "The days are counted from the dates the texts give. If a text gives the date a deal was signed or "
        "announced instead of the date it closed, the count can be off.",
    ],
    "cause_repurchase": [
        "Limits on a company buying its own shares (8 Del. C. Section 160) are not examined.",
    ],
}

NOT_HANDLED = [
    "A claim that a material adverse effect excuses a payment or a closing (the rule is in the rule "
    "graph, but this dispute form has no slot for it).",
    "Any claim by the Company or the Investors for fraud.",
    "Documents and other evidence, and who bears the burden of proof. Only what the agreed facts and "
    "the two statements say is used.",
    "Conditions on payment such as a release, interest, tax, corporate approvals, securities laws, "
    "time limits for bringing a claim, and employment law outside Delaware.",
    "Breach of an express promise to negotiate, fiduciary-duty claims, statutory employment claims, "
    "and anything not listed as a kind of claim above.",
    "Claims neither side's statement raises. The flow does not search for them.",
    "Who on the Investor side pays. Cash owed to the Founder is treated as coming from the dispute "
    "escrow and is capped at its balance, whoever owes it.",
    "The price the Company pays to take back unvested shares that do not vest. Where the Founder's "
    "employment has ended, those shares are treated as returning to the Company.",
]

AGREED_NUMBERS = (
    "total_company_shares_before", "other_shareholders_shares", "founder_vested_shares",
    "founder_unvested_shares", "repurchase_cost_per_share_cents", "company_escrow_cash_cents",
    "series_a_senior_pref_cents", "days_since_closing",
)
DECLARED_FOUNDER = ("share_value_cents", "arbitration_cost_cents")
DECLARED_INVESTOR = ("share_cost_cents", "arbitration_cost_cents")
