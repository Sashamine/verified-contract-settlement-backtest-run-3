"""Binding A-vs.-B preference elicitation and sealed double-auction clearing mechanism.

Compares two preference-elicitation mechanisms on multi-issue settlements across three
asymmetric dimensions (equity buyout, contingent earnout, and payment timing):
1. `naive_direct_report_nash`: Cheap-talk direct valuation reporting into 50/50 Nash splitting.
2. `binding_choice_double_auction`: Document-anchored 3-step binary A-vs.-B choice menus
   feeding a Chatterjee-Samuelson (k=0.5) sealed double-auction clearing gate.

All monetary values use exact integer cents and all probabilities/rates use integer basis points.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class DisputeOpportunity:
    """Multi-issue asymmetric trade opportunity layered atop a legally pruned baseline."""

    case_id: str
    domain_label: str
    # Dimension 1: Consensual equity buyout
    buyout_shares: int
    share_anchor_low_cents: int   # e.g., latest 409A per share
    share_anchor_high_cents: int  # e.g., last preferred round price per share
    true_founder_share_val_cents: int
    true_investor_share_val_cents: int
    # Dimension 2: Contingent milestone earnout vs. guaranteed cash
    earnout_face_cents: int
    true_founder_prob_bps: int    # 0..10000
    true_investor_prob_bps: int   # 0..10000
    # Dimension 3: Payment timing (7-day wire vs. 12-month installments)
    timing_principal_cents: int
    true_founder_rate_bps: int    # 0..3000 (annual liquidity discount rate)
    true_investor_rate_bps: int   # 0..3000 (annual cost of capital)


@dataclass(frozen=True)
class TradeOutcome:
    """Realized multi-issue trade terms and TRUE economic gains (evaluated at hidden true types)."""

    buyout_executed: bool
    buyout_price_per_share_cents: int
    earnout_executed: bool
    earnout_cash_offset_cents: int
    installments_executed: bool
    installment_premium_cents: int
    true_founder_gain_cents: int
    true_investor_gain_cents: int
    true_joint_surplus_cents: int


def max_theoretical_surplus_cents(opp: DisputeOpportunity) -> int:
    """Exact maximum joint surplus attainable under full information across all 3 dimensions."""
    s1 = max(0, (opp.true_investor_share_val_cents - opp.true_founder_share_val_cents) * opp.buyout_shares)
    s2 = max(0, ((opp.true_founder_prob_bps - opp.true_investor_prob_bps) * opp.earnout_face_cents) // 10_000)
    s3 = max(0, ((opp.true_investor_rate_bps - opp.true_founder_rate_bps) * opp.timing_principal_cents) // 10_000)
    return s1 + s2 + s3


def evaluate_true_outcome(
    opp: DisputeOpportunity,
    buyout_executed: bool,
    buyout_price_per_share_cents: int,
    earnout_executed: bool,
    earnout_cash_offset_cents: int,
    installments_executed: bool,
    installment_premium_cents: int,
) -> TradeOutcome:
    """Evaluate realized deal terms strictly under each party's TRUE hidden private preferences."""
    f_gain = 0
    i_gain = 0

    if buyout_executed:
        f_gain += (buyout_price_per_share_cents - opp.true_founder_share_val_cents) * opp.buyout_shares
        i_gain += (opp.true_investor_share_val_cents - buyout_price_per_share_cents) * opp.buyout_shares

    if earnout_executed:
        f_ev = (opp.true_founder_prob_bps * opp.earnout_face_cents) // 10_000
        i_ev = (opp.true_investor_prob_bps * opp.earnout_face_cents) // 10_000
        # Founder receives earnout and gives up `earnout_cash_offset_cents` of upfront cash
        f_gain += f_ev - earnout_cash_offset_cents
        i_gain += earnout_cash_offset_cents - i_ev

    if installments_executed:
        f_cost = (opp.true_founder_rate_bps * opp.timing_principal_cents) // 10_000
        i_save = (opp.true_investor_rate_bps * opp.timing_principal_cents) // 10_000
        # Founder accepts 12-month installments in exchange for `installment_premium_cents`
        f_gain += installment_premium_cents - f_cost
        i_gain += i_save - installment_premium_cents

    return TradeOutcome(
        buyout_executed=buyout_executed,
        buyout_price_per_share_cents=buyout_price_per_share_cents if buyout_executed else 0,
        earnout_executed=earnout_executed,
        earnout_cash_offset_cents=earnout_cash_offset_cents if earnout_executed else 0,
        installments_executed=installments_executed,
        installment_premium_cents=installment_premium_cents if installments_executed else 0,
        true_founder_gain_cents=f_gain,
        true_investor_gain_cents=i_gain,
        true_joint_surplus_cents=f_gain + i_gain,
    )


def naive_direct_report_nash(
    opp: DisputeOpportunity,
    rep_f_share_cents: int,
    rep_i_share_cents: int,
    rep_f_prob_bps: int,
    rep_i_prob_bps: int,
    rep_f_rate_bps: int,
    rep_i_rate_bps: int,
) -> TradeOutcome:
    """Mechanism A (Naive Direct-Report Nash): trusts stated reports clamped only to document anchors.

    Vulnerable to cheap-talk inflation: if Founder states `rep_f_share_cents` just below Investor's
    valuation, the naive Nash formula still executes and transfers ~99% of surplus to Founder.
    """
    f_sh = max(opp.share_anchor_low_cents, min(opp.share_anchor_high_cents, rep_f_share_cents))
    i_sh = max(opp.share_anchor_low_cents, min(opp.share_anchor_high_cents, rep_i_share_cents))
    f_pr = max(1000, min(9000, rep_f_prob_bps))
    i_pr = max(1000, min(9000, rep_i_prob_bps))
    f_rt = max(200, min(2500, rep_f_rate_bps))
    i_rt = max(200, min(2500, rep_i_rate_bps))

    # Naive Nash executes whenever Investor >= Founder, or even at anchor midpoint if close
    b_exec = i_sh >= f_sh and opp.buyout_shares > 0
    b_price = (f_sh + i_sh) // 2 if b_exec else 0

    e_exec = f_pr >= i_pr and opp.earnout_face_cents > 0
    e_off = (((f_pr + i_pr) // 2) * opp.earnout_face_cents) // 10_000 if e_exec else 0

    t_exec = i_rt >= f_rt and opp.timing_principal_cents > 0
    t_prem = (((f_rt + i_rt) // 2) * opp.timing_principal_cents) // 10_000 if t_exec else 0

    return evaluate_true_outcome(opp, b_exec, b_price, e_exec, e_off, t_exec, t_prem)


def binary_choice_elicit_value(low: int, high: int, choices: Sequence[str]) -> int:
    """Decode a concrete sequence of binary A-vs.-B choices into the exact bin midpoint.

    Convention across all 3 dimensions:
    - `'A'` = keep/require the higher threshold (moves lower bound up to midpoint: `low = mid`).
    - `'B'` = accept/settle at the offered midpoint (moves upper bound down to midpoint: `high = mid`).
    After `k` concrete choices (`k=3` -> 8 bins), returns `(low + high) // 2`.
    """
    lo, hi = int(low), int(high)
    for ch in choices:
        if ch not in ("A", "B"):
            raise ValueError(f"Choice must be 'A' or 'B', got {ch!r}")
        mid = (lo + hi) // 2
        if ch == "A":
            lo = mid
        else:
            hi = mid
    return (lo + hi) // 2


def truthful_binary_choices(low: int, high: int, true_val: int, steps: int = 3) -> list[str]:
    """Generate the truthful binary A-vs.-B answers for a party with reservation value `true_val`.

    At each step, midpoint `mid = (lo + hi) // 2` is offered:
    - If `true_val > mid`, party prefers keeping/requiring higher value -> `'A'` (`lo = mid`).
    - Else (`true_val <= mid`), party prefers accepting `mid` -> `'B'` (`hi = mid`).
    """
    lo, hi = int(low), int(high)
    out: list[str] = []
    for _ in range(steps):
        mid = (lo + hi) // 2
        if true_val > mid:
            out.append("A")
            lo = mid
        else:
            out.append("B")
            hi = mid
    return out


def binding_choice_double_auction(
    opp: DisputeOpportunity,
    founder_share_choices: Sequence[str],
    investor_share_choices: Sequence[str],
    founder_earnout_choices: Sequence[str],
    investor_earnout_choices: Sequence[str],
    founder_timing_choices: Sequence[str],
    investor_timing_choices: Sequence[str],
) -> TradeOutcome:
    """Mechanism B: 3-step binding A-vs.-B menus + sealed Chatterjee-Samuelson double-auction gates.

    Each party answers 3 concrete A-vs.-B choices per dimension (no abstract weights).
    Every trade clears ONLY if the sealed reservation bounds overlap (`bid >= ask`),
    clearing at the exact midpoint; aggressive bluffing crosses the counterparty's bound
    and cancels the trade (reverting to zero surplus on that leg).
    """
    # Dimension 1: Equity buyout (`investor_bid >= founder_ask`)
    f_ask = binary_choice_elicit_value(opp.share_anchor_low_cents, opp.share_anchor_high_cents, founder_share_choices)
    i_bid = binary_choice_elicit_value(opp.share_anchor_low_cents, opp.share_anchor_high_cents, investor_share_choices)
    b_exec = opp.buyout_shares > 0 and i_bid >= f_ask
    b_price = (f_ask + i_bid) // 2 if b_exec else 0

    # Dimension 2: Contingent earnout (`founder_val >= investor_cost`)
    f_prob = binary_choice_elicit_value(1000, 9000, founder_earnout_choices)
    i_prob = binary_choice_elicit_value(1000, 9000, investor_earnout_choices)
    e_exec = opp.earnout_face_cents > 0 and f_prob >= i_prob
    e_off = (((f_prob + i_prob) // 2) * opp.earnout_face_cents) // 10_000 if e_exec else 0

    # Dimension 3: 12-month installments (`investor_max_rate >= founder_min_rate`)
    f_rate = binary_choice_elicit_value(200, 2500, founder_timing_choices)
    i_rate = binary_choice_elicit_value(200, 2500, investor_timing_choices)
    t_exec = opp.timing_principal_cents > 0 and i_rate >= f_rate
    t_prem = (((f_rate + i_rate) // 2) * opp.timing_principal_cents) // 10_000 if t_exec else 0

    return evaluate_true_outcome(opp, b_exec, b_price, e_exec, e_off, t_exec, t_prem)
