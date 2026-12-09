"""FrameGraph typed claim-tree evaluator & pruner.

Every claim is evaluated through the declarative rule graph in `mechanism/rule_graph.py`
(`rules/LEGAL_RULES.json`, each rule pinned to a majority holding in `cases/CASES.json`). This
module no longer contains any hand-coded doctrinal rule.

Two views come out of the same evaluation:

- `evaluate_claim` / `prune_claims` return the original `ClaimEvaluation`: free-text briefs are
  rejected, and a claim gets zero weight when it misses a contractual precondition, is barred by a
  contract term plus a controlling holding, rests only on dicta / a dissent / a reserved question,
  or leaves a required element unmapped or backed by a false or missing premise. This view is
  kept exactly as it was so frozen benchmark results replay unchanged; it still uses the typed-in
  `merits_win_prob_bps` and the fixed adverse-inference shift.
- `evaluate_claim_graph` / `prune_claims_graph` return a `GraphEvaluation`: a status of BARRED,
  UNSUPPORTED, OPEN, STANDING or NOT_ASSESSED, the open questions the outcome turns on, and the
  ordered derivation behind it. No typed-in probability is used in this view.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable

from mechanism.rule_graph import (
    Analysis,
    EvaluationPolicy,
    canonical_form,
    RuleGraph,
    analyze_claim,
    load_rule_graph,
    replay_derivation,
)
from shared.schema import (
    CapTableAndDisputeContext,
    ClausePacket,
    PrecedentEntry,
    TypedClaim,
)

ADVERSE_INFERENCE_BPS = 3500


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


@dataclass(frozen=True)
class GraphEvaluation:
    """Graph view of one claim: status, what it turns on, and the derivation behind it."""

    claim_id: str
    claimant: str
    claim_type: str
    status: str  # BARRED | UNSUPPORTED | OPEN | STANDING | NOT_ASSESSED
    open_questions: list[dict[str, Any]]
    coverage: dict[str, Any]
    derivation: list[dict[str, Any]]
    graph_hash: str
    analysis: Analysis
    compat: ClaimEvaluation


def _analyze(
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    graph: RuleGraph | None,
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
    bar_replies: dict[str, str] | None = None,
) -> Analysis:
    if not isinstance(claim, TypedClaim):
        raise TypeError("Free-text briefs are rejected; claims must be TypedClaim instances")
    recoverable = None
    if claim.claim_type == "indemnity_breach_reimbursement":
        recoverable = _compute_indemnity_recoverable(claim.gross_damages_cents, clause)
    return analyze_claim(
        claim,
        clause,
        ctx,
        precedent_index,
        graph or load_rule_graph(),
        policy=policy,
        bar_facts=bar_facts,
        adverse_inference_bps=ADVERSE_INFERENCE_BPS,
        indemnity_recoverable_cents=recoverable,
        bar_replies=bar_replies,
    )


def _compat_evaluation(
    claim: TypedClaim, clause: ClausePacket, ctx: CapTableAndDisputeContext, analysis: Analysis
) -> ClaimEvaluation:
    """Project an analysis onto the original `ClaimEvaluation` (unchanged fields and semantics)."""
    if analysis.compat_reasons:
        return ClaimEvaluation(
            claim_id=claim.claim_id,
            claimant=claim.claimant,
            claim_type=claim.claim_type,
            admitted=False,
            status="REFUSED",
            refusal_reasons=analysis.compat_reasons,
            effective_prob_bps=0,
            admitted_cash_cents=0,
            admitted_unvested_shares=0,
            admitted_vested_shares=0,
            expected_cash_cents=0,
            adverse_inference_applied_bps=0,
            controlling_holdings_used=analysis.controlling_holdings,
            rejected_non_holding_citations=analysis.rejected_non_holdings,
        )

    eff_prob_bps = _clamp_bps(claim.merits_win_prob_bps + analysis.adverse_shift_bps)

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

    return ClaimEvaluation(
        claim_id=claim.claim_id,
        claimant=claim.claimant,
        claim_type=claim.claim_type,
        admitted=True,
        status="DISPUTED_ADMITTED" if analysis.has_disputed else "SATISFIED",
        refusal_reasons=[],
        effective_prob_bps=eff_prob_bps,
        admitted_cash_cents=admitted_cash,
        admitted_unvested_shares=admitted_unvested,
        admitted_vested_shares=admitted_vested,
        expected_cash_cents=(admitted_cash * eff_prob_bps) // 10_000,
        adverse_inference_applied_bps=analysis.adverse_shift_bps,
        controlling_holdings_used=analysis.controlling_holdings,
        rejected_non_holding_citations=analysis.rejected_non_holdings,
    )


def admitted_evaluation(
    claim: TypedClaim, clause: ClausePacket, ctx: CapTableAndDisputeContext, analysis: Analysis,
    win_prob_bps: int = 10_000,
) -> ClaimEvaluation:
    """The claim taken as admitted at a stated probability, with the contract's caps applied.

    For callers that have already decided, outside the compat view, that the claim counts (the
    flow does this once every open question has been answered one way or the other). It applies
    the same quantity caps as the compat view and nothing else: no refusal reason and no adverse
    inference is carried over.
    """
    return _compat_evaluation(
        replace(claim, merits_win_prob_bps=_clamp_bps(win_prob_bps)), clause, ctx,
        replace(analysis, compat_reasons=[], adverse_shift_bps=0, has_disputed=False),
    )


def evaluate_claim(
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    graph: RuleGraph | None = None,
) -> ClaimEvaluation:
    """Evaluate a single `TypedClaim` against contract preconditions, precedent voices, and premise bindings."""
    return _compat_evaluation(claim, clause, ctx, _analyze(claim, clause, ctx, precedent_index, graph))


def evaluate_claim_graph(
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    graph: RuleGraph | None = None,
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
    bar_replies: dict[str, str] | None = None,
) -> GraphEvaluation:
    """Graph view of a single claim.

    `bar_facts` carries the responding party's position on each condition of a bar, and
    `bar_replies` the claimant's reply (condition -> fact status).
    """
    analysis = _analyze(claim, clause, ctx, precedent_index, graph, policy, bar_facts, bar_replies)
    return GraphEvaluation(
        claim_id=claim.claim_id,
        claimant=claim.claimant,
        claim_type=claim.claim_type,
        status=analysis.status,
        open_questions=analysis.open_questions,
        coverage=analysis.coverage,
        derivation=analysis.steps,
        graph_hash=analysis.graph_hash,
        analysis=analysis,
        compat=_compat_evaluation(claim, clause, ctx, analysis),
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


def prune_claims_graph(
    claims: Iterable[TypedClaim],
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedents: Iterable[PrecedentEntry],
    graph: RuleGraph | None = None,
    policy: EvaluationPolicy | None = None,
    bar_facts_by_claim: dict[str, dict[str, str]] | None = None,
    bar_replies_by_claim: dict[str, dict[str, str]] | None = None,
) -> list[GraphEvaluation]:
    """Graph view of an entire docket."""
    index = {p.entry_id: p for p in precedents}
    facts = bar_facts_by_claim or {}
    replies = bar_replies_by_claim or {}
    return [
        evaluate_claim_graph(c, clause, ctx, index, graph, policy, facts.get(c.claim_id), replies.get(c.claim_id))
        for c in claims
    ]


def replay_graph_evaluation(
    evaluation: GraphEvaluation,
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    graph: RuleGraph | None = None,
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
    bar_replies: dict[str, str] | None = None,
) -> list[str]:
    """Re-run a graph evaluation from its inputs and report any difference from the record.

    Every field of the record is compared with a fresh evaluation: the outer status, open
    questions, coverage, derivation and compat result as well as the inner analysis. Empty means
    the record is exactly what the engine produces from these inputs against this version of the
    rule graph. It does not show that the engine or the rules are right.
    """
    graph = graph or load_rule_graph()
    recoverable = None
    if claim.claim_type == "indemnity_breach_reimbursement":
        recoverable = _compute_indemnity_recoverable(claim.gross_damages_cents, clause)
    fresh = evaluate_claim_graph(claim, clause, ctx, precedent_index, graph, policy, bar_facts, bar_replies)
    try:
        problems = replay_derivation(
            evaluation.analysis, graph, claim, clause, ctx, precedent_index,
            policy=policy, bar_facts=bar_facts, adverse_inference_bps=ADVERSE_INFERENCE_BPS,
            indemnity_recoverable_cents=recoverable, bar_replies=bar_replies,
        )
        for name in ("claim_id", "claimant", "claim_type", "status", "open_questions", "coverage",
                     "derivation", "graph_hash", "compat"):
            if canonical_form(getattr(evaluation, name)) != canonical_form(getattr(fresh, name)):
                problems.append(f"{name} of the record differs from a fresh evaluation of the same inputs")
    except Exception as exc:  # a malformed record is a failed replay, not a crash
        return [f"record is malformed and cannot be replayed: {type(exc).__name__}: {exc}"]
    return problems
