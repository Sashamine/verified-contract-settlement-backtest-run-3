# FROZEN COPY of mechanism/claim_pruner.py as of commit b768bf2, before the rule-graph rewrite.
# Kept only so tests can prove the rewritten engine reproduces the old results exactly. Do not edit.
"""FrameGraph-style (`requires / satisfies / refuses`) typed claim-tree evaluator & pruner.

Implements Invariant I3:
- Refuses free-text briefing in favor of `TypedClaim` trees over `ClausePacket` and `CASES.json`.
- Mechanically prunes (`effective_weight = 0`) any claim that:
  1. Misses a mandatory contractual precondition (e.g., 15-day written cure notice for Cause,
     expired indemnity survival window, damages below deductible/tipping basket),
  2. Is barred by an express contractual clause + controlling Delaware holding (anti-reliance
     barring extra-contractual fraud under *ABRY Partners*; express call right barring implied
     covenant override under *Nemec v. Shrader*; integration clause barring pre-signing LOI/term
     sheet promises under *ev3 v. Lesh*),
  3. Relies solely on non-holding judicial voices (`dissent`, `dicta`, `expressly_reserved`) or
     `not_decided` relations, or lacks required doctrinal case support, or
  4. Leaves any required element unmapped or backed by a `false` / `missing` factual premise.
- Applies a bounded adverse-inference probability adjustment (`+/- 3500` bps, clamped to `0..10000`)
  when a party withholds exclusive-custody evidence on a surviving `disputed` factual premise.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from shared.schema import (
    VALID_CLAIM_TYPES,
    VALID_FACT_STATUSES,
    CapTableAndDisputeContext,
    ClausePacket,
    PrecedentEntry,
    TypedClaim,
)

ADVERSE_INFERENCE_BPS = 3500

# Claim types that invoke open-textured Delaware doctrine and therefore MUST cite at least one
# controlling `holding` entry in CASES.json (cannot stand on bare assertion or dissent/dicta).
DOCTRINAL_HOLDING_REQUIRED_CLAIMS = frozenset(
    {
        "material_adverse_effect_excuse",
        "intentional_contractual_fraud",
        "extra_contractual_fraud",
        "implied_covenant_override_express_right",
        "pre_signing_term_sheet_promise",
    }
)


@dataclass(frozen=True)
class ClaimEvaluation:
    claim_id: str
    claimant: str
    claim_type: str
    admitted: bool
    status: str  # "SATISFIED" | "DISPUTED_ADMITTED" | "REFUSED"
    refusal_reasons: list[str] = field(default_factory=list)
    effective_prob_bps: int = 0
    admitted_cash_cents: int = 0
    admitted_unvested_shares: int = 0
    admitted_vested_shares: int = 0
    expected_cash_cents: int = 0
    adverse_inference_applied_bps: int = 0
    controlling_holdings_used: list[str] = field(default_factory=list)
    rejected_non_holding_citations: list[str] = field(default_factory=list)


def _clamp_bps(val: int) -> int:
    return max(0, min(10_000, val))


def _compute_indemnity_recoverable(gross_cents: int, clause: ClausePacket) -> int:
    if gross_cents <= 0:
        return 0
    if clause.indemnity_basket_type == "deductible":
        if gross_cents <= clause.indemnity_basket_cents:
            return 0
        above_basket = gross_cents - clause.indemnity_basket_cents
    else:  # tipping (strictly exceeds threshold, matching Model.lean validIndemnityBound)
        if gross_cents <= clause.indemnity_basket_cents:
            return 0
        above_basket = gross_cents
    return min(above_basket, clause.indemnity_cap_cents)


def evaluate_claim(
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
) -> ClaimEvaluation:
    """Evaluate a single `TypedClaim` against contract preconditions, precedent voices, and premise bindings."""
    reasons: list[str] = []

    if not isinstance(claim, TypedClaim):
        raise TypeError("Free-text briefs are rejected; claims must be TypedClaim instances")

    if claim.claimant not in ("founder", "investor"):
        reasons.append(f"invalid_claimant:{claim.claimant}")

    if claim.claim_type not in VALID_CLAIM_TYPES:
        reasons.append(f"unknown_claim_type:{claim.claim_type}")

    # 1. Inspect cited precedents: separate majority holdings from dicta/dissent/reserved
    controlling_holdings: list[str] = []
    rejected_non_holdings: list[str] = []
    unknown_citations: list[str] = []

    for cid in claim.cited_entry_ids:
        entry = precedent_index.get(cid)
        if entry is None:
            unknown_citations.append(cid)
            continue
        if entry.voice == "holding" and entry.relation_strength != "not_decided":
            controlling_holdings.append(cid)
        else:
            rejected_non_holdings.append(f"{cid}:{entry.voice}")

    if unknown_citations:
        reasons.append("unverified_precedent_citation:" + ",".join(unknown_citations))

    # If the claimant cited precedent entries, at least one must be a majority holding (citing ONLY
    # a dissent, dicta, or expressly reserved footnote never establishes legal authority).
    if claim.cited_entry_ids and not controlling_holdings and not unknown_citations:
        reasons.append("non_holding_authority_only:" + ",".join(rejected_non_holdings))

    if claim.claim_type in DOCTRINAL_HOLDING_REQUIRED_CLAIMS and not controlling_holdings:
        reasons.append(f"missing_controlling_holding_for_doctrinal_claim:{claim.claim_type}")

    # 2. Check precedent-encoded doctrinal bars across ALL majority holdings in the corpus
    all_holdings = [
        e for e in precedent_index.values() if e.voice == "holding" and e.relation_strength != "not_decided"
    ]

    if claim.claim_type == "extra_contractual_fraud" and clause.has_explicit_anti_reliance_clause:
        reasons.append("barred_by_explicit_anti_reliance_clause_ABRY")

    if claim.claim_type == "implied_covenant_override_express_right" and clause.express_repurchase_call_right:
        reasons.append("barred_by_express_contract_right_Nemec")

    if claim.claim_type == "pre_signing_term_sheet_promise" and clause.has_integration_clause:
        reasons.append("barred_by_integration_clause_ev3")

    # Also check any explicit `bars_claim_types` metadata on active holdings when the triggering condition holds
    premise_ok_ids = {
        p.premise_id for p in claim.premises if p.status in ("verified_exhibit", "stipulated", "disputed")
    }
    for h in all_holdings:
        if claim.claim_type not in h.bars_claim_types:
            continue
        if claim.claim_type == "extra_contractual_fraud" and not clause.has_explicit_anti_reliance_clause:
            continue
        if claim.claim_type == "implied_covenant_override_express_right" and not clause.express_repurchase_call_right:
            continue
        if claim.claim_type == "pre_signing_term_sheet_promise" and not clause.has_integration_clause:
            continue
        if claim.claim_type == "cause_repurchase_forfeiture":
            cure_ok = (not clause.cure_notice_required_for_cause) or (
                ctx.written_cure_notice_given and ctx.cure_days_afforded >= clause.cure_window_days
            )
            elems_ok = set(h.required_elements).issubset(premise_ok_ids)
            if cure_ok and elems_ok:
                continue
        if claim.claim_type == "material_adverse_effect_excuse":
            if h.entry_id in controlling_holdings and set(h.required_elements).issubset(premise_ok_ids):
                continue
        tag = f"barred_by_precedent_holding:{h.entry_id}"
        if tag not in reasons:
            reasons.append(tag)

    # 3. Check deterministic contractual preconditions (`ClausePacket` + `CapTableAndDisputeContext`)
    if claim.claim_type == "cause_repurchase_forfeiture":
        if clause.cure_notice_required_for_cause:
            if not ctx.written_cure_notice_given:
                reasons.append("missing_written_cure_notice_precondition")
            elif ctx.cure_days_afforded < clause.cure_window_days:
                reasons.append(
                    f"insufficient_cure_window_days:{ctx.cure_days_afforded}<{clause.cure_window_days}"
                )

    if claim.claim_type == "indemnity_breach_reimbursement":
        if ctx.days_since_closing > clause.indemnity_survival_days:
            reasons.append(
                f"expired_indemnity_survival_window:{ctx.days_since_closing}>{clause.indemnity_survival_days}"
            )
        recoverable = _compute_indemnity_recoverable(claim.gross_damages_cents, clause)
        if recoverable <= 0:
            reasons.append(
                f"below_indemnity_basket:{claim.gross_damages_cents}<={clause.indemnity_basket_cents}"
            )

    # Check required elements specified by cited holdings
    holding_required_elements: set[str] = set()
    for cid in controlling_holdings:
        holding_required_elements.update(precedent_index[cid].required_elements)

    all_required = set(claim.required_elements) | holding_required_elements
    if not all_required and not claim.premises:
        reasons.append("empty_premise_tree")

    premise_by_id = {p.premise_id: p for p in claim.premises}
    missing_elements = sorted(req for req in all_required if req not in premise_by_id)
    if missing_elements:
        reasons.append("missing_required_elements:" + ",".join(missing_elements))

    # 4. Evaluate factual premises & compute bounded adverse inference
    has_disputed = False
    adverse_shift_bps = 0
    for p in claim.premises:
        if p.status not in VALID_FACT_STATUSES:
            reasons.append(f"invalid_fact_status:{p.premise_id}:{p.status}")
        elif p.status in ("false", "missing"):
            reasons.append(f"unsatisfied_factual_premise:{p.premise_id}:{p.status}")
        elif p.status == "disputed":
            has_disputed = True
            if p.party_withholding_evidence == claim.claimant:
                adverse_shift_bps -= ADVERSE_INFERENCE_BPS
            elif p.party_withholding_evidence in ("founder", "investor"):
                adverse_shift_bps += ADVERSE_INFERENCE_BPS

    if reasons:
        return ClaimEvaluation(
            claim_id=claim.claim_id,
            claimant=claim.claimant,
            claim_type=claim.claim_type,
            admitted=False,
            status="REFUSED",
            refusal_reasons=reasons,
            effective_prob_bps=0,
            admitted_cash_cents=0,
            admitted_unvested_shares=0,
            admitted_vested_shares=0,
            expected_cash_cents=0,
            adverse_inference_applied_bps=0,
            controlling_holdings_used=controlling_holdings,
            rejected_non_holding_citations=rejected_non_holdings,
        )

    eff_prob_bps = _clamp_bps(claim.merits_win_prob_bps + adverse_shift_bps)

    # Clamp admitted claim quantities to physical/contractual caps
    if claim.claim_type == "indemnity_breach_reimbursement":
        admitted_cash = _compute_indemnity_recoverable(claim.gross_damages_cents, clause)
    else:
        admitted_cash = min(max(0, claim.gross_damages_cents), ctx.company_escrow_cash_cents)

    if claim.claim_type == "wrongful_termination_acceleration":
        max_accel = (ctx.founder_unvested_shares * clause.double_trigger_acceleration_pct) // 100
        admitted_unvested = min(max(0, claim.disputed_unvested_shares), max_accel)
    else:
        admitted_unvested = 0

    if claim.claim_type == "cause_repurchase_forfeiture":
        admitted_vested = min(max(0, claim.disputed_vested_shares), ctx.founder_vested_shares)
    else:
        admitted_vested = 0

    expected_cash = (admitted_cash * eff_prob_bps) // 10_000

    return ClaimEvaluation(
        claim_id=claim.claim_id,
        claimant=claim.claimant,
        claim_type=claim.claim_type,
        admitted=True,
        status="DISPUTED_ADMITTED" if has_disputed else "SATISFIED",
        refusal_reasons=[],
        effective_prob_bps=eff_prob_bps,
        admitted_cash_cents=admitted_cash,
        admitted_unvested_shares=admitted_unvested,
        admitted_vested_shares=admitted_vested,
        expected_cash_cents=expected_cash,
        adverse_inference_applied_bps=adverse_shift_bps,
        controlling_holdings_used=controlling_holdings,
        rejected_non_holding_citations=rejected_non_holdings,
    )


def prune_claims(
    claims: Iterable[TypedClaim],
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedents: Iterable[PrecedentEntry],
) -> list[ClaimEvaluation]:
    """Evaluate and prune an entire docket of Offense & Defense claims deterministically."""
    index = {p.entry_id: p for p in precedents}
    return [evaluate_claim(c, clause, ctx, index) for c in claims]
