"""Python mirror of `kernel/Waterfall.lean` for multi-tranche waterfalls and the 74-page Cogent SEC Lease."""
from __future__ import annotations

from typing import Any


def distribute_waterfall(caps: list[int], exit_proceeds: int) -> dict[str, Any]:
    """Sequential senior-to-junior waterfall matching `kernel/Waterfall.lean::distribute`."""
    rem = int(exit_proceeds)
    senior_payouts: list[int] = []
    for c in caps:
        paid = min(int(c), rem)
        senior_payouts.append(paid)
        rem -= paid
    return {
        "exit_proceeds": int(exit_proceeds),
        "caps": [int(c) for c in caps],
        "senior_payouts": senior_payouts,
        "residual_equity": rem,
        "total_distributed": sum(senior_payouts) + rem,
    }


def simulate_cogent_lease(
    sublease_rsf: int,
    sublease_rate_per_rsf: int,
    prior_defaults: int,
    holdover_days: int,
    rent_year_rate_per_rsf: int = 34,
    fmv_per_rsf: int = 40,
) -> dict[str, Any]:
    """Exact economic simulator for SEC Form 8-K Exhibit 10.1 (Accession 0001193125-25-201353).

    Verbatim contractual constants:
      - Total Premises (Sec. 1.1, p. 2): 31,518 RSF
      - Max compliant third-party sublease (Sec. 4.2.A p. 11 & Sec. 16.32.A p. 65): floor(25% * 31,518) = 7,879 RSF
      - Highest Annual Fixed Rent (Sec. 1.1, p. 2, Rent Year 7 @ $38/RSF): $1,197,684/yr
      - Security Deposit LC (Sec. 1.1 p. 2 & Sec. 16.26 p. 62): $336,192
      - Sublease profit split: 50% Landlord (Sec. 12.6 p. 35), overridden to 100% Landlord if prior_defaults >= 1 (Sec. 12.7(E) p. 36)
      - Holdover charge (Sec. 16.18 p. 60): max(150% first 30d + 200% thereafter of highest rent, 125% of FMV) on 365-day basis
    """
    total_rsf = 31518
    max_sublease_rsf = (total_rsf * 25) // 100  # 7,879
    highest_annual_rent = 1197684

    sublease_rsf = max(0, min(total_rsf, int(sublease_rsf)))
    prior_defaults = max(0, int(prior_defaults))
    holdover_days = max(0, int(holdover_days))

    gross_sublease_profit = max(0, sublease_rate_per_rsf - rent_year_rate_per_rsf) * sublease_rsf
    if prior_defaults >= 1:
        landlord_sublease_share = gross_sublease_profit
    else:
        landlord_sublease_share = gross_sublease_profit // 2
    tenant_sublease_share = gross_sublease_profit - landlord_sublease_share

    signage_preserved = (sublease_rsf <= max_sublease_rsf) and (prior_defaults <= 3)
    rofo_preserved = (sublease_rsf <= max_sublease_rsf) and (prior_defaults <= 2)

    weighted_days = 150 * holdover_days if holdover_days <= 30 else 150 * 30 + 200 * (holdover_days - 30)
    holdover_contract_charge = round((weighted_days / 100.0) / 365.0 * highest_annual_rent)
    holdover_fmv_charge = round((holdover_days / 365.0) * 1.25 * (fmv_per_rsf * total_rsf))
    holdover_total_charge = max(holdover_contract_charge, holdover_fmv_charge)

    traps_triggered = []
    if sublease_rsf > max_sublease_rsf:
        traps_triggered.append("Sec. 4.2.A (p. 11) & Sec. 16.32.A (p. 65): Sublease > 25% (7,879 RSF) forfeits Monument Signage & ROFO")
    if prior_defaults >= 1 and gross_sublease_profit > 0:
        traps_triggered.append(f"Sec. 12.7(E) (p. 36): Prior Event of Default shifts 100% of sublease profit (${gross_sublease_profit:,}/yr) to Landlord")
    if prior_defaults > 2:
        traps_triggered.append("Sec. 16.32.A (p. 65): > 2 Events of Default permanently forfeits Right of First Offer (ROFO)")
    if prior_defaults > 3:
        traps_triggered.append("Sec. 4.2.A (p. 11): > 3 Events of Default permanently forfeits Monument Signage")
    if holdover_days > 30:
        traps_triggered.append("Sec. 16.18 (p. 60): Holdover > 30 days triggers 200% step-up on Rent Year 7 highest rate ($1,197,684/yr)")

    return {
        "total_rsf": total_rsf,
        "max_compliant_sublease_rsf": max_sublease_rsf,
        "sublease_rsf": sublease_rsf,
        "gross_sublease_profit_usd": gross_sublease_profit,
        "landlord_sublease_share_usd": landlord_sublease_share,
        "tenant_sublease_share_usd": tenant_sublease_share,
        "signage_preserved": signage_preserved,
        "rofo_preserved": rofo_preserved,
        "holdover_weighted_days_x100": weighted_days,
        "holdover_charge_usd": holdover_total_charge,
        "security_deposit_usd": 336192,
        "traps_triggered": traps_triggered,
    }
