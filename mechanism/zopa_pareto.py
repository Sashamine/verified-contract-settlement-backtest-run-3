"""Exact integer-cent ZOPA calculator, multi-issue Pareto package optimizer, and Calderbank check.

Implements Invariant I5:
- Computes net-of-fee arbitration reservation bounds (`[zopa_min_net_cash_cents, zopa_max_net_cash_cents]`)
  strictly from claims that survived `claim_pruner.py` (`REFUSED` claims contribute exact `0`).
- Searches multi-issue settlement packages (`cash`, `vested_shares_retained`,
  `unvested_shares_accelerated`, `warrant_extension_months`) obeying all cap-table conservation
  and cash-cap invariants, maximizing the Nash Bargaining Product subject to Pareto-dominating
  (or matching in constant-sum symmetric cases) the 50/50 cash-only midpoint split.
- Evaluates two-sided contractual *Calderbank* fee-shifting incentives.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from mechanism.claim_pruner import ClaimEvaluation
from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage


@dataclass(frozen=True)
class ZopaAndParetoResult:
    zopa_exists: bool
    zopa_min_net_cash_cents: int
    zopa_max_net_cash_cents: int
    zopa_width_cents: int
    founder_batna_utility_cents: int
    investor_batna_utility_cents: int
    cash_midpoint_package: SettlementPackage
    cash_midpoint_founder_utility_cents: int
    cash_midpoint_investor_utility_cents: int
    recommended_package: SettlementPackage
    recommended_founder_utility_cents: int
    recommended_investor_utility_cents: int
    pareto_joint_gain_over_midpoint_cents: int
    pareto_strictly_dominates_midpoint: bool


def founder_package_utility_cents(ctx: CapTableAndDisputeContext, pkg: SettlementPackage) -> int:
    net_cash = pkg.cash_company_to_founder_cents - pkg.cash_founder_to_company_cents
    equity_val = (
        pkg.founder_vested_shares_retained + pkg.founder_unvested_shares_accelerated
    ) * ctx.founder_share_value_cents
    warrant_val = pkg.warrant_extension_months * ctx.founder_warrant_extension_value_per_month_cents
    return net_cash + equity_val + warrant_val


def investor_package_utility_cents(ctx: CapTableAndDisputeContext, pkg: SettlementPackage) -> int:
    net_cash_to_founder = pkg.cash_company_to_founder_cents - pkg.cash_founder_to_company_cents
    treasury_val = pkg.treasury_returned_shares * ctx.investor_share_cost_cents
    warrant_cost = pkg.warrant_extension_months * ctx.investor_warrant_extension_cost_per_month_cents
    return -net_cash_to_founder + treasury_val - warrant_cost


def build_conserved_package(
    ctx: CapTableAndDisputeContext,
    net_cash_to_founder_cents: int,
    vested_retained: int,
    unvested_accelerated: int,
    warrant_months: int = 0,
) -> SettlementPackage:
    vested_retained = max(0, min(ctx.founder_vested_shares, vested_retained))
    vested_repurchased = ctx.founder_vested_shares - vested_retained
    unvested_accelerated = max(0, min(ctx.founder_unvested_shares, unvested_accelerated))
    unvested_forfeited = ctx.founder_unvested_shares - unvested_accelerated
    treasury_returned = vested_repurchased + unvested_forfeited

    if net_cash_to_founder_cents >= 0:
        c_to_f = net_cash_to_founder_cents
        c_to_c = 0
    else:
        c_to_f = 0
        c_to_c = -net_cash_to_founder_cents

    return SettlementPackage(
        cash_company_to_founder_cents=c_to_f,
        cash_founder_to_company_cents=c_to_c,
        founder_vested_shares_retained=vested_retained,
        founder_vested_shares_repurchased=vested_repurchased,
        founder_unvested_shares_accelerated=unvested_accelerated,
        founder_unvested_shares_forfeited=unvested_forfeited,
        treasury_returned_shares=treasury_returned,
        warrant_extension_months=max(0, min(ctx.max_warrant_extension_months, warrant_months)),
    )


def _candidate_share_steps(total: int, anchor: int, extra_anchors: Iterable[int] = ()) -> list[int]:
    pts = {0, total, max(0, min(total, anchor))}
    for ea in extra_anchors:
        pts.add(max(0, min(total, ea)))
    if total > 0:
        for k in range(1, 20):
            pts.add((total * k) // 20)
    return sorted(pts)


@dataclass(frozen=True)
class ArbitrationOutcome:
    """What the surviving claims come to if nothing is settled, before either side's costs."""

    retained_vested_shares: int
    repurchased_vested_shares: int
    accelerated_unvested_shares: int
    treasury_returned_shares: int
    cash_to_founder_cents: int
    cash_to_company_cents: int
    net_cash_to_founder_cents: int
    max_founder_to_company_cash_cents: int


def expected_arbitration_outcome(
    ctx: CapTableAndDisputeContext,
    clause: ClausePacket,
    evaluations: Iterable[ClaimEvaluation],
) -> ArbitrationOutcome:
    """Expected outcome across admitted claims only, with the contract's caps applied. With every
    admitted claim at 10,000 bps this is the outcome if each of them succeeds in full."""
    admitted = [ev for ev in evaluations if ev.admitted]

    # 1. Compute expected arbitration outcome across surviving claims ONLY
    exp_repurchased_vested = 0
    exp_accel_unvested = 0
    exp_founder_cash_claims = 0
    exp_investor_cash_claims = 0
    max_admitted_indemnity_cash = 0

    for ev in admitted:
        if ev.claimant == "investor":
            if ev.claim_type == "cause_repurchase_forfeiture":
                exp_repurchased_vested += (ev.admitted_vested_shares * ev.effective_prob_bps) // 10_000
            exp_investor_cash_claims += ev.expected_cash_cents
            if ev.claim_type == "indemnity_breach_reimbursement":
                max_admitted_indemnity_cash += ev.admitted_cash_cents
        elif ev.claimant == "founder":
            if ev.claim_type == "wrongful_termination_acceleration":
                exp_accel_unvested += (ev.admitted_unvested_shares * ev.effective_prob_bps) // 10_000
            exp_founder_cash_claims += ev.expected_cash_cents

    exp_repurchased_vested = min(ctx.founder_vested_shares, exp_repurchased_vested)
    exp_retained_vested = ctx.founder_vested_shares - exp_repurchased_vested
    exp_accel_unvested = min(ctx.founder_unvested_shares, exp_accel_unvested)
    exp_treasury_returned = exp_repurchased_vested + (ctx.founder_unvested_shares - exp_accel_unvested)

    repurchase_cost_cash = exp_repurchased_vested * ctx.repurchase_cost_per_share_cents
    exp_cash_to_founder = min(ctx.company_escrow_cash_cents, repurchase_cost_cash + exp_founder_cash_claims)

    if ctx.days_since_closing > clause.indemnity_survival_days:
        max_founder_to_company_cash = 0
    else:
        max_founder_to_company_cash = min(clause.indemnity_cap_cents, max_admitted_indemnity_cash)

    exp_cash_to_company = min(clause.indemnity_cap_cents, exp_investor_cash_claims)
    if ctx.days_since_closing > clause.indemnity_survival_days:
        exp_cash_to_company = 0

    exp_net_cash = exp_cash_to_founder - exp_cash_to_company

    return ArbitrationOutcome(
        retained_vested_shares=exp_retained_vested,
        repurchased_vested_shares=exp_repurchased_vested,
        accelerated_unvested_shares=exp_accel_unvested,
        treasury_returned_shares=exp_treasury_returned,
        cash_to_founder_cents=exp_cash_to_founder,
        cash_to_company_cents=exp_cash_to_company,
        net_cash_to_founder_cents=exp_net_cash,
        max_founder_to_company_cash_cents=max_founder_to_company_cash,
    )


def solve_zopa_and_pareto(
    ctx: CapTableAndDisputeContext,
    clause: ClausePacket,
    evaluations: Iterable[ClaimEvaluation],
) -> ZopaAndParetoResult:
    """Compute exact ZOPA bounds from pruned claim evaluations and find the Pareto-optimal package."""
    outcome = expected_arbitration_outcome(ctx, clause, evaluations)
    exp_retained_vested = outcome.retained_vested_shares
    exp_accel_unvested = outcome.accelerated_unvested_shares
    exp_treasury_returned = outcome.treasury_returned_shares
    exp_net_cash = outcome.net_cash_to_founder_cents
    max_founder_to_company_cash = outcome.max_founder_to_company_cash_cents

    # Pre-fee expected arbitration wealth and post-fee BATNAs
    founder_pre_fee = exp_net_cash + (exp_retained_vested + exp_accel_unvested) * ctx.founder_share_value_cents
    investor_pre_fee = -exp_net_cash + exp_treasury_returned * ctx.investor_share_cost_cents

    founder_batna = founder_pre_fee - ctx.founder_arb_cost_cents
    investor_batna = investor_pre_fee - ctx.investor_arb_cost_cents

    # Cash-only ZOPA holding equity fixed at expected arbitration equity split
    zopa_min_cash = exp_net_cash - ctx.founder_arb_cost_cents
    zopa_max_cash = exp_net_cash + ctx.investor_arb_cost_cents

    # Enforce physical/Lean cash bounds on cash transfers: [-max_founder_to_company_cash, company_escrow_cash_cents]
    cash_floor_cap = -max_founder_to_company_cash
    cash_ceil_cap = ctx.company_escrow_cash_cents

    eff_zopa_min = max(cash_floor_cap, zopa_min_cash)
    eff_zopa_max = min(cash_ceil_cap, zopa_max_cash)
    zopa_exists = eff_zopa_min <= eff_zopa_max
    zopa_width = max(0, eff_zopa_max - eff_zopa_min)

    if zopa_exists:
        mid_cash = (eff_zopa_min + eff_zopa_max) // 2
    else:
        mid_cash = max(cash_floor_cap, min(cash_ceil_cap, (zopa_min_cash + zopa_max_cash) // 2))

    midpoint_pkg = build_conserved_package(
        ctx=ctx,
        net_cash_to_founder_cents=mid_cash,
        vested_retained=exp_retained_vested,
        unvested_accelerated=exp_accel_unvested,
        warrant_months=0,
    )
    mid_uf = founder_package_utility_cents(ctx, midpoint_pkg)
    mid_ui = investor_package_utility_cents(ctx, midpoint_pkg)

    # 2. Multi-issue discrete lattice search with exact closed-form Nash-optimal integer cash transfer
    max_contract_accel = (ctx.founder_unvested_shares * clause.double_trigger_acceleration_pct) // 100
    vested_grid = _candidate_share_steps(ctx.founder_vested_shares, exp_retained_vested)
    unvested_grid = _candidate_share_steps(
        ctx.founder_unvested_shares, exp_accel_unvested, extra_anchors=(max_contract_accel,)
    )
    warrant_grid = sorted(
        {m for m in (0, 3, 6, 12, 18, 24, ctx.max_warrant_extension_months) if 0 <= m <= ctx.max_warrant_extension_months}
    )

    best_pkg = midpoint_pkg
    best_uf = mid_uf
    best_ui = mid_ui
    best_nash = max(0, mid_uf - founder_batna) * max(0, mid_ui - investor_batna)
    best_joint = mid_uf + mid_ui

    for r_vest in vested_grid:
        for a_unvest in unvested_grid:
            t_ret = (ctx.founder_vested_shares - r_vest) + (ctx.founder_unvested_shares - a_unvest)
            for w_mo in warrant_grid:
                ef = (r_vest + a_unvest) * ctx.founder_share_value_cents + (
                    w_mo * ctx.founder_warrant_extension_value_per_month_cents
                )
                ei = t_ret * ctx.investor_share_cost_cents - (
                    w_mo * ctx.investor_warrant_extension_cost_per_month_cents
                )

                # Feasible cash interval requiring:
                # (1) Lean cash bounds: cash_floor_cap <= C <= cash_ceil_cap
                # (2) Individual rationality: founder_batna <= ef + C  and  investor_batna <= ei - C
                # (3) Weak Pareto dominance over cash midpoint: mid_uf <= ef + C  and  mid_ui <= ei - C
                low_c = max(cash_floor_cap, founder_batna - ef, mid_uf - ef)
                high_c = min(cash_ceil_cap, ei - investor_batna, ei - mid_ui)
                if low_c > high_c:
                    continue

                # Unrestricted Nash Bargaining maximizer: (ef + C - founder_batna) == (ei - C - investor_batna)
                num = (ei - investor_batna) - (ef - founder_batna)
                c_star_floor = num // 2
                candidates_c = {
                    low_c,
                    high_c,
                    max(low_c, min(high_c, c_star_floor)),
                    max(low_c, min(high_c, c_star_floor + 1)),
                }
                for c_val in candidates_c:
                    uf = ef + c_val
                    ui = ei - c_val
                    nash = (uf - founder_batna) * (ui - investor_batna)
                    joint = uf + ui
                    if (nash > best_nash) or (nash == best_nash and joint > best_joint):
                        best_nash = nash
                        best_joint = joint
                        best_uf = uf
                        best_ui = ui
                        best_pkg = build_conserved_package(
                            ctx=ctx,
                            net_cash_to_founder_cents=c_val,
                            vested_retained=r_vest,
                            unvested_accelerated=a_unvest,
                            warrant_months=w_mo,
                        )

    joint_gain = (best_uf + best_ui) - (mid_uf + mid_ui)
    strictly_dom = (best_uf >= mid_uf and best_ui >= mid_ui) and (best_uf > mid_uf or best_ui > mid_ui)

    return ZopaAndParetoResult(
        zopa_exists=zopa_exists,
        zopa_min_net_cash_cents=eff_zopa_min,
        zopa_max_net_cash_cents=eff_zopa_max,
        zopa_width_cents=zopa_width,
        founder_batna_utility_cents=founder_batna,
        investor_batna_utility_cents=investor_batna,
        cash_midpoint_package=midpoint_pkg,
        cash_midpoint_founder_utility_cents=mid_uf,
        cash_midpoint_investor_utility_cents=mid_ui,
        recommended_package=best_pkg,
        recommended_founder_utility_cents=best_uf,
        recommended_investor_utility_cents=best_ui,
        pareto_joint_gain_over_midpoint_cents=joint_gain,
        pareto_strictly_dominates_midpoint=strictly_dom,
    )


def evaluate_calderbank_rejection(
    ctx: CapTableAndDisputeContext,
    clause: ClausePacket,
    rejecting_party: str,  # "founder" | "investor"
    offered_utility_cents: int,
    realized_pre_fee_arbitration_utility_cents: int,
    bad_faith_or_public_policy_carveout: bool = False,
) -> dict[str, int | bool]:
    """Compute post-arbitration net utility under the two-sided contractual Calderbank fee-shifting rule."""
    if rejecting_party not in ("founder", "investor"):
        raise ValueError(f"Unknown rejecting_party: {rejecting_party!r}")

    own_fee = ctx.founder_arb_cost_cents if rejecting_party == "founder" else ctx.investor_arb_cost_cents
    other_fee = ctx.investor_arb_cost_cents if rejecting_party == "founder" else ctx.founder_arb_cost_cents

    net_before_shift = realized_pre_fee_arbitration_utility_cents - own_fee
    buffer_cents = (abs(offered_utility_cents) * clause.calderbank_zopa_buffer_bps) // 10_000
    threshold_to_beat = offered_utility_cents - buffer_cents

    fee_shifted = (
        clause.calderbank_fee_shifting_enabled
        and not bad_faith_or_public_policy_carveout
        and net_before_shift < threshold_to_beat
    )
    shifted_fee_paid = other_fee if fee_shifted else 0
    final_net_utility = net_before_shift - shifted_fee_paid

    return {
        "fee_shifted": fee_shifted,
        "own_fee_cents": own_fee,
        "shifted_counterparty_fee_cents": shifted_fee_paid,
        "threshold_to_beat_cents": threshold_to_beat,
        "final_net_utility_cents": final_net_utility,
        "strictly_worse_than_accepting_offer": final_net_utility < offered_utility_cents,
    }
