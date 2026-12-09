#!/usr/bin/env python3
"""Generate 18 real-scale unseen multi-domain contracts (6 SaaS MSAs, 6 Leases, 6 Supply-Chain EPCs).

Each contract has:
  - 9 coupled levers (1 cash transfer + 4 three-tier {0,1,2} levers + 4 binary {0,1} levers = 1,296 discrete combos)
  - 7 interlocking cross-clause legal/underwriting/lender riders (3 implies_ge, 2 implies_le, 2 simultaneous weighted_sum_le caps)
  - Unambiguous commercial prose dossiers (no pre-built JSON)
  - Exact Nash-optimal package certified in Lean 4.36.0 (zero sorryAx / zero native_decide)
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


def _build_saas_real(idx: int, rng: random.Random) -> dict:
    deal_id = f"R{idx:02d}"
    vendors = ["Helios Cloud", "StratosDB", "Kestrel Analytics", "VantaGrid", "CinderAI", "Northstar Data"]
    buyers = ["Meridian Health", "Apex Logistics", "Cobalt Financial", "Redwood Bio", "Summit Retail", "Ironclad Manufacturing"]
    vendor, buyer = vendors[idx - 1], buyers[idx - 1]

    min_fee = rng.choice([200, 220, 240, 260])
    max_fee = min_fee + rng.choice([300, 340, 380])
    min_ded_fee = min_fee + rng.choice([90, 110, 130])

    # 8 discrete levers: 4 three-tier {0,1,2} + 4 binary {0,1}
    # Asymmetric valuations ($k/unit) with mixed signs (e.g. multi_year_lock favors Vendor +, costs Buyer -)
    v_cap, b_cap = -rng.choice([22, 26, 30]), rng.choice([40, 46, 52])
    v_sla, b_sla = -rng.choice([18, 22, 26]), rng.choice([36, 42, 48])
    v_sup, b_sup = -rng.choice([14, 18, 22]), rng.choice([30, 36, 42])
    v_term, b_term = rng.choice([34, 40, 46]), -rng.choice([14, 18, 22])  # multi_year_term favors Vendor

    v_aud, b_aud = -rng.choice([12, 16, 20]), rng.choice([28, 34, 40])
    v_res, b_res = -rng.choice([24, 28, 32]), rng.choice([48, 56, 64])
    v_dr, b_dr = -rng.choice([18, 22, 26]), rng.choice([38, 46, 54])
    v_esc, b_esc = -rng.choice([10, 14, 18]), rng.choice([26, 32, 38])

    risk_cap = rng.choice([6, 7])
    ops_cap = rng.choice([5, 6])
    base_fee = min_fee + 30
    batna_a, batna_b = base_fee - 15, -base_fee - 15

    levers = (
        LeverSpec("cash_fee", (min_fee, max_fee), is_cash_transfer=True),
        LeverSpec("liability_cap", (0, 1, 2), False, v_cap, b_cap),
        LeverSpec("sla_tier", (0, 1, 2), False, v_sla, b_sla),
        LeverSpec("support_tier", (0, 1, 2), False, v_sup, b_sup),
        LeverSpec("multi_year_term", (0, 1, 2), False, v_term, b_term),
        LeverSpec("audit_right", (0, 1), False, v_aud, b_aud),
        LeverSpec("data_residency", (0, 1), False, v_res, b_res),
        LeverSpec("dr_failover", (0, 1), False, v_dr, b_dr),
        LeverSpec("source_escrow", (0, 1), False, v_esc, b_esc),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "cash_fee", "lo": min_fee, "hi": max_fee}),
        DealConstraintSpec("var_bounds", {"var": "liability_cap", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "sla_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "support_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "multi_year_term", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "audit_right", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "data_residency", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "dr_failover", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "source_escrow", "lo": 0, "hi": 1}),
        # 7 interlocking riders
        DealConstraintSpec("implies_ge", {"cond_var": "sla_tier", "cond_min": 2, "target_var": "data_residency", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "data_residency", "cond_min": 1, "target_var": "dr_failover", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "liability_cap", "cond_min": 2, "target_var": "audit_right", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "data_residency", "cond_min": 1, "target_var": "cash_fee", "min_val": min_ded_fee}),
        DealConstraintSpec("implies_le", {"cond_var": "source_escrow", "cond_min": 1, "target_var": "liability_cap", "max_val": 1}),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["liability_cap", 2], ["sla_tier", 2], ["audit_right", 1], ["source_escrow", 2]], "limit": risk_cap},
        ),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["sla_tier", 1], ["support_tier", 2], ["data_residency", 2], ["dr_failover", 1]], "limit": ops_cap},
        ),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — ENTERPRISE SAAS MSA (9 LEVERS, 7 RIDERS)\n"
        f"Parties: Party A = {vendor} (Vendor); Party B = {buyer} (Enterprise Customer). Figures in $k (integers).\n"
        f"Levers (linear per-unit utility in $k):\n"
        f"- cash_fee: integer in [{min_fee}, {max_fee}] (cash transfer: Party A +1, Party B -1).\n"
        f"- liability_cap: {{0,1,2}} (1x/2x/3x). Party A = {v_cap}/unit; Party B = +{b_cap}/unit.\n"
        f"- sla_tier: {{0,1,2}} (99.5%/99.9%/99.99%). Party A = {v_sla}/unit; Party B = +{b_sla}/unit.\n"
        f"- support_tier: {{0,1,2}} (Email/24x7/Dedicated TAM). Party A = {v_sup}/unit; Party B = +{b_sup}/unit.\n"
        f"- multi_year_term: {{0,1,2}} (1yr/2yr/3yr lock-in). Party A = +{v_term}/unit; Party B = {b_term}/unit.\n"
        f"- audit_right: {{0,1}} (SOC2/Annual onsite). Party A = {v_aud}/unit; Party B = +{b_aud}/unit.\n"
        f"- data_residency: {{0,1}} (Multi-tenant/Dedicated). Party A = {v_res}/unit; Party B = +{b_res}/unit.\n"
        f"- dr_failover: {{0,1}} (Standard/Active-active DR). Party A = {v_dr}/unit; Party B = +{b_dr}/unit.\n"
        f"- source_escrow: {{0,1}} (None/Iron Mountain escrow). Party A = {v_esc}/unit; Party B = +{b_esc}/unit.\n"
        f"Walk-Away Baselines (BATNA, $k): Party A = {batna_a}; Party B = {batna_b}.\n"
        f"Hard Legal & Underwriting Riders (ALL 7 MUST HOLD):\n"
        f"1. SLA Rider 4.2: Mission-critical SLA (sla_tier >= 2) requires dedicated residency (data_residency >= 1).\n"
        f"2. Cloud Continuity Rider 5.1: Dedicated residency (data_residency >= 1) requires active-active DR failover (dr_failover >= 1).\n"
        f"3. Cyber Insurance Rider 7.4: 3x super-cap (liability_cap >= 2) requires annual onsite audit (audit_right >= 1).\n"
        f"4. Dedicated Cluster Floor 9.1: Dedicated residency (data_residency >= 1) requires annual fee >= ${min_ded_fee}k (cash_fee >= {min_ded_fee}).\n"
        f"5. IP/Escrow Cap 11.2: If source-code escrow is included (source_escrow >= 1), liability cap cannot exceed 2x (liability_cap <= 1).\n"
        f"6. Board Underwriting Risk Cap: 2*liability_cap + 2*sla_tier + 1*audit_right + 2*source_escrow <= {risk_cap}.\n"
        f"7. SRE Operations Capacity Cap: 1*sla_tier + 2*support_tier + 2*data_residency + 1*dr_failover <= {ops_cap}.\n"
    )
    return {"deal_graph": dg, "domain": "saas_msa", "prose": prose}


def _build_lease_real(idx: int, rng: random.Random) -> dict:
    deal_id = f"R{idx:02d}"
    landlords = ["Beacon Properties", "Pacific Tower REIT", "Harborview Holdings", "Granite Realty", "Skyline Capital", "MetroSquare Trust"]
    tenants = ["Aether Robotics", "Pulse HealthTech", "Lumina Design", "Veridian Energy", "Quanta Labs", "Crestline Media"]
    landlord, tenant = landlords[idx - 7], tenants[idx - 7]

    min_rent = rng.choice([260, 280, 300, 320])
    max_rent = min_rent + rng.choice([320, 360, 400])
    min_rofr_rent = min_rent + rng.choice([95, 115, 135])

    l_term, t_term = rng.choice([34, 40, 46]), -rng.choice([14, 18, 22])
    l_ti, t_ti = -rng.choice([24, 28, 32]), rng.choice([42, 48, 54])
    l_free, t_free = -rng.choice([18, 22, 26]), rng.choice([36, 42, 48])
    l_park, t_park = -rng.choice([12, 16, 20]), rng.choice([28, 34, 40])

    l_rofr, t_rofr = -rng.choice([16, 20, 24]), rng.choice([38, 44, 52])
    l_sub, t_sub = -rng.choice([14, 18, 22]), rng.choice([32, 38, 44])
    l_sign, t_sign = -rng.choice([12, 16, 20]), rng.choice([30, 36, 42])
    l_capex, t_capex = -rng.choice([16, 20, 24]), rng.choice([34, 42, 50])

    debt_cap = rng.choice([6, 7])
    bldg_cap = rng.choice([4, 5])
    base_rent = min_rent + 30
    batna_a, batna_b = base_rent - 15, -base_rent - 15

    levers = (
        LeverSpec("annual_rent", (min_rent, max_rent), is_cash_transfer=True),
        LeverSpec("lease_term", (0, 1, 2), False, l_term, t_term),
        LeverSpec("ti_allowance", (0, 1, 2), False, l_ti, t_ti),
        LeverSpec("free_rent_months", (0, 1, 2), False, l_free, t_free),
        LeverSpec("parking_tier", (0, 1, 2), False, l_park, t_park),
        LeverSpec("expansion_rofr", (0, 1), False, l_rofr, t_rofr),
        LeverSpec("sublease_right", (0, 1), False, l_sub, t_sub),
        LeverSpec("building_signage", (0, 1), False, l_sign, t_sign),
        LeverSpec("opex_cap", (0, 1), False, l_capex, t_capex),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "annual_rent", "lo": min_rent, "hi": max_rent}),
        DealConstraintSpec("var_bounds", {"var": "lease_term", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "ti_allowance", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "free_rent_months", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "parking_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "expansion_rofr", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "sublease_right", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "building_signage", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "opex_cap", "lo": 0, "hi": 1}),
        # 7 interlocking riders
        DealConstraintSpec("implies_ge", {"cond_var": "ti_allowance", "cond_min": 2, "target_var": "lease_term", "min_val": 2}),
        DealConstraintSpec("implies_ge", {"cond_var": "building_signage", "cond_min": 1, "target_var": "lease_term", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "expansion_rofr", "cond_min": 1, "target_var": "annual_rent", "min_val": min_rofr_rent}),
        DealConstraintSpec("implies_le", {"cond_var": "sublease_right", "cond_min": 1, "target_var": "ti_allowance", "max_val": 1}),
        DealConstraintSpec("implies_le", {"cond_var": "opex_cap", "cond_min": 1, "target_var": "free_rent_months", "max_val": 1}),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["ti_allowance", 2], ["free_rent_months", 2], ["opex_cap", 2], ["sublease_right", 1]], "limit": debt_cap},
        ),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["parking_tier", 2], ["expansion_rofr", 2], ["building_signage", 2], ["sublease_right", 1]], "limit": bldg_cap},
        ),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — CLASS-A COMMERCIAL OFFICE LEASE (9 LEVERS, 7 RIDERS)\n"
        f"Parties: Party A = {landlord} (Landlord); Party B = {tenant} (Tenant). Figures in $k/yr (integers).\n"
        f"Levers (linear per-unit utility in $k):\n"
        f"- annual_rent: integer in [{min_rent}, {max_rent}] (cash transfer: Party A +1, Party B -1).\n"
        f"- lease_term: {{0,1,2}} (3yr/5yr/7yr). Party A = +{l_term}/unit; Party B = {t_term}/unit.\n"
        f"- ti_allowance: {{0,1,2}} (As-is/Standard/Full Turnkey). Party A = {l_ti}/unit; Party B = +{t_ti}/unit.\n"
        f"- free_rent_months: {{0,1,2}} (0m/3m/6m abatement). Party A = {l_free}/unit; Party B = +{t_free}/unit.\n"
        f"- parking_tier: {{0,1,2}} (Unreserved/Reserved/Executive). Party A = {l_park}/unit; Party B = +{t_park}/unit.\n"
        f"- expansion_rofr: {{0,1}} (None/Adjacent floor ROFR). Party A = {l_rofr}/unit; Party B = +{t_rofr}/unit.\n"
        f"- sublease_right: {{0,1}} (Consent/Pre-approved). Party A = {l_sub}/unit; Party B = +{t_sub}/unit.\n"
        f"- building_signage: {{0,1}} (None/Facade signage). Party A = {l_sign}/unit; Party B = +{t_sign}/unit.\n"
        f"- opex_cap: {{0,1}} (Uncapped/3% OpEx cap). Party A = {l_capex}/unit; Party B = +{t_capex}/unit.\n"
        f"Walk-Away Baselines (BATNA, $k): Party A = {batna_a}; Party B = {batna_b}.\n"
        f"Hard Mortgage Lender & REIT Covenants (ALL 7 MUST HOLD):\n"
        f"1. Lender SNDA 6.1: Full turnkey TI (ti_allowance >= 2) requires a 7-year term (lease_term >= 2).\n"
        f"2. Facade Signage Rule 8.4: Exterior building signage (building_signage >= 1) requires at least a 5-year term (lease_term >= 1).\n"
        f"3. REIT Revenue Floor 14.2: Adjacent-floor ROFR (expansion_rofr >= 1) requires annual_rent >= ${min_rofr_rent}k (annual_rent >= {min_rofr_rent}).\n"
        f"4. Anti-Arbitrage Rider 11.3: Pre-approved sublease rights (sublease_right >= 1) cap TI at Standard (ti_allowance <= 1).\n"
        f"5. Cash-Flow Protection 15.1: A 3% OpEx cap (opex_cap >= 1) caps free rent abatement at tier 1 (free_rent_months <= 1).\n"
        f"6. Senior Debt Cash-Concession Basket: 2*ti_allowance + 2*free_rent_months + 2*opex_cap + 1*sublease_right <= {debt_cap}.\n"
        f"7. Building Amenity & Control Basket: 2*parking_tier + 2*expansion_rofr + 2*building_signage + 1*sublease_right <= {bldg_cap}.\n"
    )
    return {"deal_graph": dg, "domain": "commercial_lease", "prose": prose}


def _build_supply_real(idx: int, rng: random.Random) -> dict:
    deal_id = f"R{idx:02d}"
    suppliers = ["PrecisionFab GmbH", "Kuroda Components", "TitanForge Supply", "Atlas MicroSystems", "Vanguard Foundry", "Orbis Assemblies"]
    oems = ["Solstice EV", "AeroPulse Systems", "Helix Medical", "TerraGrid Power", "NovaDrone Corp", "Boreal Robotics"]
    supplier, oem = suppliers[idx - 13], oems[idx - 13]

    min_price = rng.choice([220, 240, 260, 280])
    max_price = min_price + rng.choice([300, 340, 380])
    min_buf_price = min_price + rng.choice([85, 105, 125])

    s_lead, o_lead = -rng.choice([20, 24, 28]), rng.choice([40, 46, 52])
    s_war, o_war = -rng.choice([14, 18, 22]), rng.choice([32, 38, 44])
    s_flex, o_flex = -rng.choice([16, 20, 24]), rng.choice([34, 40, 46])
    s_vol, o_vol = rng.choice([32, 38, 44]), -rng.choice([14, 18, 22])  # volume_commit favors Supplier

    s_excl, o_excl = rng.choice([44, 52, 60]), -rng.choice([18, 22, 26])  # sole_source favors Supplier
    s_buf, o_buf = -rng.choice([16, 20, 24]), rng.choice([38, 46, 54])
    s_qa, o_qa = -rng.choice([12, 16, 20]), rng.choice([28, 36, 44])
    s_ld, o_ld = -rng.choice([18, 22, 26]), rng.choice([38, 44, 50])

    wc_cap = rng.choice([6, 7])
    line_cap = rng.choice([5, 6])
    base_price = min_price + 30
    batna_a, batna_b = base_price - 15, -base_price - 15

    levers = (
        LeverSpec("batch_price", (min_price, max_price), is_cash_transfer=True),
        LeverSpec("lead_time_tier", (0, 1, 2), False, s_lead, o_lead),
        LeverSpec("warranty_tier", (0, 1, 2), False, s_war, o_war),
        LeverSpec("surge_flex_tier", (0, 1, 2), False, s_flex, o_flex),
        LeverSpec("volume_commit", (0, 1, 2), False, s_vol, o_vol),
        LeverSpec("sole_source", (0, 1), False, s_excl, o_excl),
        LeverSpec("buffer_stock", (0, 1), False, s_buf, o_buf),
        LeverSpec("onsite_qa", (0, 1), False, s_qa, o_qa),
        LeverSpec("delay_ld_clause", (0, 1), False, s_ld, o_ld),
    )
    constraints = (
        DealConstraintSpec("var_bounds", {"var": "batch_price", "lo": min_price, "hi": max_price}),
        DealConstraintSpec("var_bounds", {"var": "lead_time_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "warranty_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "surge_flex_tier", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "volume_commit", "lo": 0, "hi": 2}),
        DealConstraintSpec("var_bounds", {"var": "sole_source", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "buffer_stock", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "onsite_qa", "lo": 0, "hi": 1}),
        DealConstraintSpec("var_bounds", {"var": "delay_ld_clause", "lo": 0, "hi": 1}),
        # 7 interlocking riders
        DealConstraintSpec("implies_ge", {"cond_var": "lead_time_tier", "cond_min": 2, "target_var": "sole_source", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "warranty_tier", "cond_min": 2, "target_var": "buffer_stock", "min_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "buffer_stock", "cond_min": 1, "target_var": "batch_price", "min_val": min_buf_price}),
        DealConstraintSpec("implies_le", {"cond_var": "delay_ld_clause", "cond_min": 1, "target_var": "surge_flex_tier", "max_val": 1}),
        DealConstraintSpec("implies_ge", {"cond_var": "surge_flex_tier", "cond_min": 2, "target_var": "volume_commit", "min_val": 1}),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["warranty_tier", 2], ["buffer_stock", 2], ["onsite_qa", 1], ["delay_ld_clause", 2]], "limit": wc_cap},
        ),
        DealConstraintSpec(
            "weighted_sum_le",
            {"terms": [["lead_time_tier", 2], ["surge_flex_tier", 2], ["buffer_stock", 1], ["onsite_qa", 1]], "limit": line_cap},
        ),
    )
    dg = DealGraph(deal_id, levers, constraints, batna_a, batna_b)

    prose = (
        f"CONTRACT DOSSIER {deal_id} — SUPPLY-CHAIN & EPC MANUFACTURING AGREEMENT (9 LEVERS, 7 RIDERS)\n"
        f"Parties: Party A = {supplier} (Supplier); Party B = {oem} (OEM Buyer). Figures in $k/quarter (integers).\n"
        f"Levers (linear per-unit utility in $k):\n"
        f"- batch_price: integer in [{min_price}, {max_price}] (cash transfer: Party A +1, Party B -1).\n"
        f"- lead_time_tier: {{0,1,2}} (8wk/4wk/2wk dedicated). Party A = {s_lead}/unit; Party B = +{o_lead}/unit.\n"
        f"- warranty_tier: {{0,1,2}} (12m/24m/36m). Party A = {s_war}/unit; Party B = +{o_war}/unit.\n"
        f"- surge_flex_tier: {{0,1,2}} (0%/+20%/+40% surge). Party A = {s_flex}/unit; Party B = +{o_flex}/unit.\n"
        f"- volume_commit: {{0,1,2}} (Spot/Annual/Multi-year take-or-pay). Party A = +{s_vol}/unit; Party B = {o_vol}/unit.\n"
        f"- sole_source: {{0,1}} (Dual-source/Sole-source). Party A = +{s_excl}/unit; Party B = {o_excl}/unit.\n"
        f"- buffer_stock: {{0,1}} (None/30-day consignment). Party A = {s_buf}/unit; Party B = +{o_buf}/unit.\n"
        f"- onsite_qa: {{0,1}} (Cert only/Embedded QA engineer). Party A = {s_qa}/unit; Party B = +{o_qa}/unit.\n"
        f"- delay_ld_clause: {{0,1}} (None/Strict liquidated damages). Party A = {s_ld}/unit; Party B = +{o_ld}/unit.\n"
        f"Walk-Away Baselines (BATNA, $k): Party A = {batna_a}; Party B = {batna_b}.\n"
        f"Hard Factory & Quality Covenants (ALL 7 MUST HOLD):\n"
        f"1. Line-Allocation Clause 3.3: Dedicated 2-week line (lead_time_tier >= 2) requires sole-source exclusivity (sole_source >= 1).\n"
        f"2. RMA Quality SLA 8.2: 36-month extended warranty (warranty_tier >= 2) requires 30-day buffer stock (buffer_stock >= 1).\n"
        f"3. Carrying-Cost Floor 10.1: 30-day buffer stock (buffer_stock >= 1) requires batch_price >= ${min_buf_price}k (batch_price >= {min_buf_price}).\n"
        f"4. Penalty/Surge Guard 12.4: Strict delay liquidated damages (delay_ld_clause >= 1) cap surge flexibility at +20% (surge_flex_tier <= 1).\n"
        f"5. Capacity Reservation 13.1: +40% surge flexibility (surge_flex_tier >= 2) requires at least annual volume commitment (volume_commit >= 1).\n"
        f"6. Working-Capital & Warranty Exposure Cap: 2*warranty_tier + 2*buffer_stock + 1*onsite_qa + 2*delay_ld_clause <= {wc_cap}.\n"
        f"7. Factory Line-Capacity Basket: 2*lead_time_tier + 2*surge_flex_tier + 1*buffer_stock + 1*onsite_qa <= {line_cap}.\n"
    )
    return {"deal_graph": dg, "domain": "supply_chain_epc", "prose": prose}


def main() -> int:
    rng = random.Random(20261209)
    contracts = []
    for i in range(1, 7):
        contracts.append(_build_saas_real(i, rng))
    for i in range(7, 13):
        contracts.append(_build_lease_real(i, rng))
    for i in range(13, 19):
        contracts.append(_build_supply_real(i, rng))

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

    out_path = ROOT / "eval_raw" / "UNSEEN_REALSCALE_18.json"
    out_path.write_text(json.dumps({"seed": 20261209, "count": len(out_records), "levers_per_contract": 9, "discrete_combinations": 1296, "contracts": out_records}, indent=2) + "\n", encoding="utf-8")

    trial_dir = Path("/private/tmp/draper-realscale-trial")
    trial_dir.mkdir(parents=True, exist_ok=True)
    empty_dir = Path("/private/tmp/draper-realscale-empty")
    empty_dir.mkdir(parents=True, exist_ok=True)

    dossiers_text = "\n" + ("=" * 72 + "\n").join(rec["prose"] for rec in out_records)

    raw_prompt = (
        "You are an expert commercial contract negotiator and mediator. Below are 18 completely independent "
        "real-scale commercial contract dossiers (R01 through R18) across SaaS MSAs, Commercial Leases, and Supply-Chain EPC contracts. "
        "Each contract has 9 coupled levers and 7 interlocking hard covenants.\n"
        "For EACH of the 18 contracts (R01 through R18), propose the single best binding deal package that:\n"
        "1. Satisfies EVERY ONE of the 7 hard legal, insurance, lender, and capacity covenants (zero violations),\n"
        "2. Beats both parties' walk-away baselines (BATNA), and\n"
        "3. Maximizes win-win joint surplus and splits the surplus fairly (Nash bargaining).\n\n"
        "CRITICAL OUTPUT FORMAT: Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) "
        "mapping each deal_id ('R01'..'R18') to an object with all 9 exact integer lever values for that contract.\n"
        + dossiers_text
    )

    compiler_prompt = (
        "You are a neutral legal-to-math compiler. Below are 18 real-scale commercial contract dossiers (R01 through R18) "
        "across SaaS MSAs, Commercial Leases, and Supply-Chain EPC contracts.\n"
        "Do NOT solve or pick a settlement package yourself. Instead, translate EACH dossier into a structured DealGraph JSON "
        "object so a downstream deterministic optimizer and formal Lean 4 verifier can solve it.\n\n"
        "Each DealGraph entry under its deal_id ('R01'..'R18') MUST have this exact schema:\n"
        "{\n"
        '  "deal_id": "R01",\n'
        '  "batna_a": int,\n'
        '  "batna_b": int,\n'
        '  "levers": [\n'
        '    {"name": "cash_fee", "domain_values": [lo, hi], "is_cash_transfer": true, "party_a_weight": 0, "party_b_weight": 0},\n'
        '    {"name": "liability_cap", "domain_values": [0, 1, 2], "is_cash_transfer": false, "party_a_weight": -22, "party_b_weight": 40}\n'
        "  ],\n"
        '  "constraints": [\n'
        '    {"kind": "var_bounds", "params": {"var": "name", "lo": int, "hi": int}},\n'
        '    {"kind": "implies_ge", "params": {"cond_var": "x", "cond_min": int, "target_var": "y", "min_val": int}},\n'
        '    {"kind": "implies_le", "params": {"cond_var": "x", "cond_min": int, "target_var": "y", "max_val": int}},\n'
        '    {"kind": "weighted_sum_le", "params": {"terms": [["x", int], ["y", int]], "limit": int}}\n'
        "  ]\n"
        "}\n\n"
        "CRITICAL OUTPUT FORMAT: Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) "
        "mapping each deal_id ('R01'..'R18') to its compiled DealGraph object.\n"
        + dossiers_text
    )

    (trial_dir / "RAW_PROMPT.txt").write_text(raw_prompt, encoding="utf-8")
    (trial_dir / "COMPILER_PROMPT.txt").write_text(compiler_prompt, encoding="utf-8")
    print("GENERATED 18/18 REAL-SCALE CONTRACTS (9 levers, 1296 combos, 7 riders): all Lean 4.36.0 certified!")
    print(f"Written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
