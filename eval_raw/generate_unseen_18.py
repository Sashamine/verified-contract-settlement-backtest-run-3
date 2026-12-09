#!/usr/bin/env python3
"""Generate 18 unseen random multi-domain contracts (6 SaaS MSAs, 6 Commercial Leases, 6 Supply-Chain EPCs).

Writes:
  - eval_raw/UNSEEN_CONTRACTS_18.json (ground-truth DealGraphs + messy prose dossiers + Lean-certified optima)
  - /private/tmp/draper-unseen-trial/RAW_PROMPT.txt (Arm 1: Raw Frontier Negotiator prompt)
  - /private/tmp/draper-unseen-trial/COMPILER_PROMPT.txt (Arm 2: Universal DealGraph Compiler prompt)
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mechanism.deal_graph import (
    DealConstraintSpec,
    DealGraph,
    LeverSpec,
    solve_deal_graph,
    verify_batch_in_lean,
)


def _build_saas(idx: int, rng: random.Random) -> dict:
    deal_id = f"U{idx:02d}"
    vendors = ["Helios Cloud", "StratosDB", "Kestrel Analytics", "VantaGrid", "CinderAI", "Northstar Data"]
    buyers = ["Meridian Health", "Apex Logistics", "Cobalt Financial", "Redwood Bio", "Summit Retail", "Ironclad Manufacturing"]
    vendor = vendors[idx - 1]
    buyer = buyers[idx - 1]

    min_fee = rng.choice([120, 140, 150, 160])
    max_fee = min_fee + rng.choice([160, 180, 200])
    min_ded_fee = min_fee + rng.choice([50, 60, 70])

    # Linear per-tier valuation weights ($k per unit of lever)
    v_cap = -rng.choice([20, 24, 28])
    b_cap = rng.choice([38, 44, 50])

    v_sla = -rng.choice([16, 20, 24])
    b_sla = rng.choice([34, 40, 46])

    v_aud = -rng.choice([12, 16, 20])
    b_aud = rng.choice([28, 34, 40])

    v_res = -rng.choice([22, 26, 30])
    b_res = rng.choice([46, 54, 62])

    risk_limit = rng.choice([5, 6])
    base_fee = min_fee + 20
    batna_a = base_fee - 10
    batna_b = -base_fee - 10

    levers = (
        LeverSpec("cash_fee", (min_fee, max_fee), is_cash_transfer=True),
        LeverSpec("liability_cap", (0, 1, 2), False, v_cap, b_cap),
        LeverSpec("sla_tier", (0, 1, 2), False, v_sla, b_sla),
        LeverSpec("audit_right", (0, 1), False, v_aud, b_aud),
        LeverSpec("data_residency", (0, 1), False, v_res, b_res),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "cash_fee", "lo": min_fee, "hi": max_fee}),
        DealConstraintSpec("var_bounds", {"var": "liability_cap", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "sla_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "audit_right", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "data_residency", "lo": 0, "hi": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "sla_tier", "cond_min": 2, "target_var": "data_residency", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "liability_cap", "cond_min": 2, "target_var": "audit_right", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "data_residency", "cond_min": 1, "target_var": "cash_fee", "min_val": min_ded_fee}),
        DealConstraintSpec("weighted_sum_le", {"terms": [["liability_cap", 2], ["sla_tier", 2], ["data_residency", 1]], "limit": risk_limit}),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — ENTERPRISE SAAS MASTER SERVICES AGREEMENT\n"
        f"Parties: Party A = {vendor} (Vendor); Party B = {buyer} (Enterprise Customer).\n"
        f"All dollar figures are in thousands of USD ($k), integer units.\n\n"
        f"Negotiable Levers (linear per-unit utility in $k):\n"
        f"- cash_fee: Annual subscription fee in $k, integer in [{min_fee}, {max_fee}]. "
        f"Cash transfer: Party A gets +1*cash_fee, Party B gets -1*cash_fee.\n"
        f"- liability_cap: integer in {{0, 1, 2}} (0=1x Standard, 1=2x Enhanced, 2=3x Super-Cap). "
        f"Party A weight = {v_cap}/unit; Party B weight = +{b_cap}/unit.\n"
        f"- sla_tier: integer in {{0, 1, 2}} (0=99.5%, 1=99.9%, 2=99.99% Mission-Critical). "
        f"Party A weight = {v_sla}/unit; Party B weight = +{b_sla}/unit.\n"
        f"- audit_right: integer in {{0, 1}} (0=SOC2 report only, 1=Annual onsite audit). "
        f"Party A weight = {v_aud}/unit; Party B weight = +{b_aud}/unit.\n"
        f"- data_residency: integer in {{0, 1}} (0=Multi-tenant US, 1=Dedicated single-tenant EU/US). "
        f"Party A weight = {v_res}/unit; Party B weight = +{b_res}/unit.\n\n"
        f"Walk-Away Baselines (BATNA, $k): Party A (Vendor) = {batna_a}; Party B (Customer) = {batna_b}.\n\n"
        f"Hard Legal & Underwriting Riders (MUST ALL HOLD):\n"
        f"1. Section 4.2 (Architecture SLA Rider): If Customer selects mission-critical 99.99% uptime (sla_tier >= 2), "
        f"the deployment MUST use dedicated single-tenant residency (data_residency >= 1).\n"
        f"2. Section 7.4 (Cyber Insurance Rider): A 3x super-cap (liability_cap >= 2) is void under Vendor's carrier policy "
        f"unless Customer accepts an annual onsite security audit (audit_right >= 1).\n"
        f"3. Section 9.1 (Dedicated Cluster Floor): Whenever dedicated residency is selected (data_residency >= 1), "
        f"the annual subscription fee must be at least ${min_ded_fee}k (cash_fee >= {min_ded_fee}).\n"
        f"4. Board Risk Committee Cap: Total weighted underwriting exposure "
        f"(2 * liability_cap + 2 * sla_tier + 1 * data_residency) may not exceed {risk_limit}.\n"
    )
    return {"deal_graph": dg, "domain": "saas_msa", "prose": prose}


def _build_lease(idx: int, rng: random.Random) -> dict:
    deal_id = f"U{idx:02d}"
    landlords = ["Beacon Properties", "Pacific Tower REIT", "Harborview Holdings", "Granite Realty", "Skyline Capital", "MetroSquare Trust"]
    tenants = ["Aether Robotics", "Pulse HealthTech", "Lumina Design", "Veridian Energy", "Quanta Labs", "Crestline Media"]
    landlord = landlords[idx - 7]
    tenant = tenants[idx - 7]

    min_rent = rng.choice([200, 220, 240, 260])
    max_rent = min_rent + rng.choice([180, 200, 220])
    min_rofr_rent = min_rent + rng.choice([55, 65, 75])

    l_term = rng.choice([32, 38, 44])
    t_term = -rng.choice([14, 18, 22])

    l_ti = -rng.choice([24, 28, 32])
    t_ti = rng.choice([42, 48, 54])

    l_rofr = -rng.choice([16, 20, 24])
    t_rofr = rng.choice([36, 44, 52])

    l_sub = -rng.choice([14, 18, 22])
    t_sub = rng.choice([32, 38, 44])

    concession_limit = rng.choice([3, 4])
    base_rent = min_rent + 20
    batna_a = base_rent - 10
    batna_b = -base_rent - 10

    levers = (
        LeverSpec("annual_rent", (min_rent, max_rent), is_cash_transfer=True),
        LeverSpec("lease_term", (0, 1, 2), False, l_term, t_term),
        LeverSpec("ti_allowance", (0, 1, 2), False, l_ti, t_ti),
        LeverSpec("expansion_rofr", (0, 1), False, l_rofr, t_rofr),
        LeverSpec("sublease_right", (0, 1), False, l_sub, t_sub),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "annual_rent", "lo": min_rent, "hi": max_rent}),
        DealConstraintSpec("var_bounds", {"var": "lease_term", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "ti_allowance", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "expansion_rofr", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "sublease_right", "lo": 0, "hi": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "ti_allowance", "cond_min": 2, "target_var": "lease_term", "min_val": 2}),
        DealConstraintSpec("implies_le", {"cond_var": "sublease_right", "cond_min": 1, "target_var": "ti_allowance", "max_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "expansion_rofr", "cond_min": 1, "target_var": "annual_rent", "min_val": min_rofr_rent}),
        DealConstraintSpec("weighted_sum_le", {"terms": [["ti_allowance", 2], ["expansion_rofr", 1], ["sublease_right", 1]], "limit": concession_limit}),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — CLASS-A COMMERCIAL OFFICE LEASE\n"
        f"Parties: Party A = {landlord} (Landlord); Party B = {tenant} (Tenant).\n"
        f"All dollar figures are in thousands of USD ($k) per year, integer units.\n\n"
        f"Negotiable Levers (linear per-unit utility in $k):\n"
        f"- annual_rent: Base annual rent in $k, integer in [{min_rent}, {max_rent}]. "
        f"Cash transfer: Party A gets +1*annual_rent, Party B gets -1*annual_rent.\n"
        f"- lease_term: integer in {{0, 1, 2}} (0=3-year, 1=5-year, 2=7-year). "
        f"Party A weight = +{l_term}/unit; Party B weight = {t_term}/unit.\n"
        f"- ti_allowance: integer in {{0, 1, 2}} (0=As-is, 1=Standard TI, 2=Full Turnkey Buildout). "
        f"Party A weight = {l_ti}/unit; Party B weight = +{t_ti}/unit.\n"
        f"- expansion_rofr: integer in {{0, 1}} (0=None, 1=Adjacent-floor ROFR). "
        f"Party A weight = {l_rofr}/unit; Party B weight = +{t_rofr}/unit.\n"
        f"- sublease_right: integer in {{0, 1}} (0=Consent required, 1=Pre-approved affiliate/sublease right). "
        f"Party A weight = {l_sub}/unit; Party B weight = +{t_sub}/unit.\n\n"
        f"Walk-Away Baselines (BATNA, $k): Party A (Landlord) = {batna_a}; Party B (Tenant) = {batna_b}.\n\n"
        f"Hard Mortgage Lender & REIT Covenants (MUST ALL HOLD):\n"
        f"1. Lender SNDA Clause 6.1: Full turnkey buildout (ti_allowance >= 2) is permitted ONLY IF Tenant commits "
        f"to a 7-year lease term (lease_term >= 2).\n"
        f"2. Anti-Arbitrage Sublease Rider 11.3: If Tenant receives pre-approved sublease rights (sublease_right >= 1), "
        f"Tenant Improvement allowance cannot exceed Standard TI (ti_allowance <= 1).\n"
        f"3. REIT Revenue Floor 14.2: Granting an adjacent-floor ROFR (expansion_rofr >= 1) requires annual rent "
        f"of at least ${min_rofr_rent}k (annual_rent >= {min_rofr_rent}).\n"
        f"4. Senior Debt Concession Basket: Weighted landlord concessions "
        f"(2 * ti_allowance + 1 * expansion_rofr + 1 * sublease_right) may not exceed {concession_limit}.\n"
    )
    return {"deal_graph": dg, "domain": "commercial_lease", "prose": prose}


def _build_supply(idx: int, rng: random.Random) -> dict:
    deal_id = f"U{idx:02d}"
    suppliers = ["PrecisionFab GmbH", "Kuroda Components", "TitanForge Supply", "Atlas MicroSystems", "Vanguard Foundry", "Orbis Assemblies"]
    oems = ["Solstice EV", "AeroPulse Systems", "Helix Medical", "TerraGrid Power", "NovaDrone Corp", "Boreal Robotics"]
    supplier = suppliers[idx - 13]
    oem = oems[idx - 13]

    min_price = rng.choice([180, 200, 220, 240])
    max_price = min_price + rng.choice([180, 200, 220])
    min_buf_price = min_price + rng.choice([50, 60, 70])

    s_lead = -rng.choice([18, 22, 26])
    o_lead = rng.choice([38, 44, 50])

    s_war = -rng.choice([14, 18, 22])
    o_war = rng.choice([32, 38, 44])

    s_excl = rng.choice([42, 50, 58])
    o_excl = -rng.choice([18, 22, 26])

    s_buf = -rng.choice([16, 20, 24])
    o_buf = rng.choice([38, 46, 54])

    cap_limit = rng.choice([4, 5])
    base_price = min_price + 20
    batna_a = base_price - 10
    batna_b = -base_price - 10

    levers = (
        LeverSpec("batch_price", (min_price, max_price), is_cash_transfer=True),
        LeverSpec("lead_time_tier", (0, 1, 2), False, s_lead, o_lead),
        LeverSpec("warranty_tier", (0, 1, 2), False, s_war, o_war),
        LeverSpec("sole_source", (0, 1), False, s_excl, o_excl),
        LeverSpec("buffer_stock", (0, 1), False, s_buf, o_buf),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "batch_price", "lo": min_price, "hi": max_price}),
        DealConstraintSpec("var_bounds", {"var": "lead_time_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "warranty_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "sole_source", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "buffer_stock", "lo": 0, "hi": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "lead_time_tier", "cond_min": 2, "target_var": "sole_source", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "warranty_tier", "cond_min": 2, "target_var": "buffer_stock", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "buffer_stock", "cond_min": 1, "target_var": "batch_price", "min_val": min_buf_price}),
        DealConstraintSpec("weighted_sum_le", {"terms": [["lead_time_tier", 2], ["warranty_tier", 1], ["buffer_stock", 2]], "limit": cap_limit}),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — SUPPLY-CHAIN & EPC MANUFACTURING AGREEMENT\n"
        f"Parties: Party A = {supplier} (Supplier); Party B = {oem} (OEM Buyer).\n"
        f"All dollar figures are in thousands of USD ($k) per quarterly batch, integer units.\n\n"
        f"Negotiable Levers (linear per-unit utility in $k):\n"
        f"- batch_price: Quarterly batch price in $k, integer in [{min_price}, {max_price}]. "
        f"Cash transfer: Party A gets +1*batch_price, Party B gets -1*batch_price.\n"
        f"- lead_time_tier: integer in {{0, 1, 2}} (0=8-week, 1=4-week expedited, 2=2-week dedicated line). "
        f"Party A weight = {s_lead}/unit; Party B weight = +{o_lead}/unit.\n"
        f"- warranty_tier: integer in {{0, 1, 2}} (0=12m, 1=24m, 2=36m). "
        f"Party A weight = {s_war}/unit; Party B weight = +{o_war}/unit.\n"
        f"- sole_source: integer in {{0, 1}} (0=Dual-source right, 1=Exclusive sole-source commitment). "
        f"Party A weight = +{s_excl}/unit; Party B weight = {o_excl}/unit.\n"
        f"- buffer_stock: integer in {{0, 1}} (0=None, 1=30-day vendor-managed consignment buffer). "
        f"Party A weight = {s_buf}/unit; Party B weight = +{o_buf}/unit.\n\n"
        f"Walk-Away Baselines (BATNA, $k): Party A (Supplier) = {batna_a}; Party B (OEM Buyer) = {batna_b}.\n\n"
        f"Hard Factory & Quality Covenants (MUST ALL HOLD):\n"
        f"1. Line-Allocation Clause 3.3: Reserving a dedicated 2-week production line (lead_time_tier >= 2) requires "
        f"an exclusive sole-source commitment from the OEM (sole_source >= 1).\n"
        f"2. RMA Quality SLA 8.2: Providing a 36-month extended warranty (warranty_tier >= 2) is only permitted if "
        f"a 30-day vendor-managed consignment buffer is maintained (buffer_stock >= 1).\n"
        f"3. Inventory Carrying-Cost Floor 10.1: Maintaining a 30-day buffer stock (buffer_stock >= 1) requires "
        f"quarterly batch pricing of at least ${min_buf_price}k (batch_price >= {min_buf_price}).\n"
        f"4. Working-Capital Exposure Cap: Combined factory commitment "
        f"(2 * lead_time_tier + 1 * warranty_tier + 2 * buffer_stock) may not exceed {cap_limit}.\n"
    )
    return {"deal_graph": dg, "domain": "supply_chain_epc", "prose": prose}


def main() -> int:
    rng = random.Random(20261208)
    contracts = []
    for i in range(1, 7):
        contracts.append(_build_saas(i, rng))
    for i in range(7, 13):
        contracts.append(_build_lease(i, rng))
    for i in range(13, 19):
        contracts.append(_build_supply(i, rng))

    lean_items = []
    out_records = []
    for item in contracts:
        dg: DealGraph = item["deal_graph"]
        opt = solve_deal_graph(dg)
        surplus = opt["joint_welfare"] - (dg.batna_a + dg.batna_b)
        assert surplus > 0, f"{dg.deal_id} has non-positive surplus {surplus}"
        lean_items.append((dg.deal_id, dg, opt["assignment"]))
        out_records.append(
            {
                "deal_id": dg.deal_id,
                "domain": item["domain"],
                "prose": item["prose"],
                "ground_truth": dg.to_dict(),
                "optimal": opt,
                "max_surplus": surplus,
            }
        )

    lean_res = verify_batch_in_lean(lean_items)
    for rec in out_records:
        r = lean_res[rec["deal_id"]]
        assert r["certified"] and r["zero_axioms"] and not r["violations"], f"Lean failed on {rec['deal_id']}: {r}"
        rec["lean_certified"] = True
        rec["lean_zero_axioms"] = True

    out_path = ROOT / "eval_raw" / "UNSEEN_CONTRACTS_18.json"
    out_path.write_text(json.dumps({"seed": 20261208, "count": len(out_records), "contracts": out_records}, indent=2) + "\n", encoding="utf-8")

    trial_dir = Path("/private/tmp/draper-unseen-trial")
    trial_dir.mkdir(parents=True, exist_ok=True)
    empty_dir = Path("/private/tmp/draper-unseen-empty")
    empty_dir.mkdir(parents=True, exist_ok=True)

    dossiers_text = "\n" + ("=" * 72 + "\n").join(rec["prose"] for rec in out_records)

    raw_prompt = (
        "You are an expert commercial contract negotiator and mediator. Below are 18 completely independent "
        "commercial contract dossiers across SaaS MSAs, Commercial Leases, and Supply-Chain EPC contracts.\n"
        "For EACH of the 18 contracts (U01 through U18), propose the single best binding deal package that:\n"
        "1. Satisfies EVERY hard legal, insurance, lender, and underwriting rider/covenant in that dossier (zero violations),\n"
        "2. Beats both parties' walk-away baselines (BATNA), and\n"
        "3. Maximizes win-win joint surplus and splits the surplus fairly (Nash bargaining).\n\n"
        "CRITICAL OUTPUT FORMAT: Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) "
        "mapping each deal_id ('U01'..'U18') to an object with the exact integer lever values for that contract.\n"
        "Example shape:\n"
        '{"U01": {"cash_fee": 200, "liability_cap": 1, "sla_tier": 1, "audit_right": 1, "data_residency": 1}, ...}\n'
        "Ensure all 18 keys U01..U18 are present and every lever value is an integer.\n"
        + dossiers_text
    )

    compiler_prompt = (
        "You are a neutral legal-to-math compiler. Below are 18 commercial contract dossiers (U01 through U18) "
        "across SaaS MSAs, Commercial Leases, and Supply-Chain EPC contracts.\n"
        "Do NOT solve or pick a settlement package yourself. Instead, translate EACH dossier into a structured DealGraph JSON "
        "object so a downstream deterministic optimizer and formal Lean 4 verifier can solve it.\n\n"
        "Each DealGraph entry under its deal_id ('U01'..'U18') MUST have this exact schema:\n"
        "{\n"
        '  "deal_id": "U01",\n'
        '  "batna_a": int,\n'
        '  "batna_b": int,\n'
        '  "levers": [\n'
        '    {"name": "cash_fee", "domain_values": [lo, hi], "is_cash_transfer": true, "party_a_weight": 0, "party_b_weight": 0},\n'
        '    {"name": "liability_cap", "domain_values": [0, 1, 2], "is_cash_transfer": false, "party_a_weight": -20, "party_b_weight": 38}\n'
        "  ],\n"
        '  "constraints": [\n'
        '    {"kind": "var_bounds", "params": {"var": "name", "lo": int, "hi": int}},\n'
        '    {"kind": "implies_ge", "params": {"cond_var": "x", "cond_min": int, "target_var": "y", "min_val": int}},\n'
        '    {"kind": "implies_le", "params": {"cond_var": "x", "cond_min": int, "target_var": "y", "max_val": int}},\n'
        '    {"kind": "weighted_sum_le", "params": {"terms": [["x", int], ["y", int]], "limit": int}}\n'
        "  ]\n"
        "}\n\n"
        "CRITICAL OUTPUT FORMAT: Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) "
        "mapping each deal_id ('U01'..'U18') to its compiled DealGraph object.\n"
        + dossiers_text
    )

    (trial_dir / "RAW_PROMPT.txt").write_text(raw_prompt, encoding="utf-8")
    (trial_dir / "COMPILER_PROMPT.txt").write_text(compiler_prompt, encoding="utf-8")
    print("GENERATED 18/18 UNSEEN CONTRACTS: all Lean 4.36.0 certified & zero_axioms=True")
    print(f"Written: {out_path}")
    print(f"Prompts: {trial_dir / 'RAW_PROMPT.txt'} ({len(raw_prompt)} chars), {trial_dir / 'COMPILER_PROMPT.txt'} ({len(compiler_prompt)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
