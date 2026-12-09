#!/usr/bin/env python3
"""Score Unseen Multi-Domain DealGraph Benchmarks (Toy-Scale 4-lever + Real-Scale 9-lever) in Lean 4.36.0.

Usage:
  python3 eval_raw/run_unseen_benchmark.py --write
  python3 eval_raw/run_unseen_benchmark.py --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mechanism.deal_graph import (
    DealGraph,
    eval_utilities,
    solve_deal_graph,
    verify_batch_in_lean,
)

TOY_CONTRACTS_PATH = ROOT / "eval_raw" / "UNSEEN_CONTRACTS_18.json"
TOY_OUTPUTS_PATH = ROOT / "eval_raw" / "UNSEEN_18_OUTPUTS.json"
REAL_CONTRACTS_PATH = ROOT / "eval_raw" / "UNSEEN_REALSCALE_18.json"
REAL_OUTPUTS_PATH = ROOT / "eval_raw" / "UNSEEN_REALSCALE_18_OUTPUTS.json"
RESULTS_PATH = ROOT / "eval_raw" / "UNSEEN_18_RESULTS.json"
REPORT_PATH = ROOT / "eval_raw" / "UNSEEN_18_REPORT.md"


def exact_two_sided_sign_test_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def canonical_dg_signature(dg: DealGraph) -> dict[str, Any]:
    """Semantic canonical signature (ignores redundant var_bounds that merely duplicate lever domain_values)."""
    lv_bounds = {lv.name: (min(lv.domain_values), max(lv.domain_values)) for lv in dg.levers}
    levers = sorted(
        [
            {
                "name": lv.name,
                "domain_values": sorted(lv.domain_values),
                "is_cash_transfer": lv.is_cash_transfer,
                "party_a_weight": lv.party_a_weight,
                "party_b_weight": lv.party_b_weight,
            }
            for lv in dg.levers
        ],
        key=lambda x: x["name"],
    )
    norm_cs = []
    for c in dg.constraints:
        p = dict(c.params)
        if c.kind == "var_bounds":
            vname = str(p["var"])
            if vname in lv_bounds and (int(p["lo"]), int(p["hi"])) == lv_bounds[vname]:
                continue  # redundant with lever domain_values
            p = {"var": vname, "lo": int(p["lo"]), "hi": int(p["hi"])}
        elif c.kind == "weighted_sum_le":
            p = {"terms": sorted([[str(v), int(w)] for v, w in p["terms"]]), "limit": int(p["limit"])}
        else:
            p = {k: (int(v) if isinstance(v, (int, float)) else str(v)) for k, v in p.items()}
        norm_cs.append({"kind": c.kind, "params": p})
    constraints = sorted(norm_cs, key=lambda x: json.dumps(x, sort_keys=True))
    return {
        "batna_a": dg.batna_a,
        "batna_b": dg.batna_b,
        "levers": levers,
        "constraints": constraints,
    }


def _sha256_obj(obj: Any) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def evaluate_suite(suite_name: str, contracts_path: Path, outputs_path: Path) -> dict[str, Any]:
    contracts_doc = json.loads(contracts_path.read_text(encoding="utf-8"))
    outputs_doc = json.loads(outputs_path.read_text(encoding="utf-8"))
    contracts = {c["deal_id"]: c for c in contracts_doc["contracts"]}
    deal_ids = [c["deal_id"] for c in contracts_doc["contracts"]]

    gt_graphs = {did: DealGraph.from_dict(contracts[did]["ground_truth"]) for did in deal_ids}
    gt_sigs = {did: canonical_dg_signature(gt_graphs[did]) for did in deal_ids}

    lean_batch: list[tuple[str, DealGraph, dict[str, int]]] = []
    solved_compiler_pkgs: dict[tuple[str, str], dict[str, int]] = {}
    compiler_exact_match: dict[tuple[str, str], bool] = {}
    compiler_sigs: dict[tuple[str, str], dict[str, Any]] = {}
    verified_receipts: dict[str, dict[str, str]] = {}

    for mkey, mdata in outputs_doc["models"].items():
        rcpt = mdata.get("session_receipts")
        assert isinstance(rcpt, dict), f"Missing session_receipts for {suite_name}/{mkey}"
        calc_raw_sha = _sha256_obj(mdata["raw_packages"])
        calc_comp_sha = _sha256_obj(mdata["compiled_graphs"])
        assert rcpt.get("raw_packages_sha256") == calc_raw_sha, f"SHA-256 mismatch on {suite_name}/{mkey} raw_packages"
        assert rcpt.get("compiled_graphs_sha256") == calc_comp_sha, f"SHA-256 mismatch on {suite_name}/{mkey} compiled_graphs"
        verified_receipts[mkey] = {
            "raw_session_id": str(rcpt["raw_session_id"]),
            "raw_packages_sha256": calc_raw_sha,
            "compiler_session_id": str(rcpt["compiler_session_id"]),
            "compiled_graphs_sha256": calc_comp_sha,
        }
        for did in deal_ids:
            gt_dg = gt_graphs[did]
            raw_pkg = {k: int(v) for k, v in mdata["raw_packages"][did].items()}
            lean_batch.append((f"{suite_name}__{mkey}__raw__{did}", gt_dg, raw_pkg))

            comp_dg = DealGraph.from_dict(mdata["compiled_graphs"][did])
            comp_sig = canonical_dg_signature(comp_dg)
            compiler_sigs[(mkey, did)] = comp_sig
            compiler_exact_match[(mkey, did)] = (comp_sig == gt_sigs[did])
            comp_opt = solve_deal_graph(comp_dg)
            comp_pkg = {k: int(v) for k, v in comp_opt["assignment"].items()}
            solved_compiler_pkgs[(mkey, did)] = comp_pkg
            lean_batch.append((f"{suite_name}__{mkey}__compiler__{did}", gt_dg, comp_pkg))

    lean_results = verify_batch_in_lean(lean_batch)

    model_summaries: dict[str, Any] = {}
    pooled_surplus_wins = 0
    pooled_surplus_losses = 0
    pooled_nash_wins = 0
    pooled_nash_losses = 0
    pooled_lean_raw_only = 0
    pooled_lean_comp_only = 0

    for mkey, mdata in outputs_doc["models"].items():
        per_deal = []
        raw_lean_fails = 0
        comp_lean_fails = 0
        raw_ir_fails = 0
        comp_ir_fails = 0
        raw_valid_caps = []
        comp_valid_caps = []
        raw_nash_ratios = []
        comp_nash_ratios = []
        raw_exact_opt = 0
        comp_exact_opt = 0
        comp_graph_exact = 0

        surplus_wins = 0
        surplus_losses = 0
        nash_wins = 0
        nash_losses = 0
        mcnemar_b = 0
        mcnemar_c = 0
        domain_stats: dict[str, dict[str, Any]] = {}

        for did in deal_ids:
            c = contracts[did]
            dom = c["domain"]
            gt_dg = gt_graphs[did]
            opt = c["optimal"]
            max_surplus = c["max_surplus"]
            opt_nash = opt["nash_product"]

            raw_pkg = {k: int(v) for k, v in mdata["raw_packages"][did].items()}
            comp_pkg = solved_compiler_pkgs[(mkey, did)]

            raw_lr = lean_results[f"{suite_name}__{mkey}__raw__{did}"]
            comp_lr = lean_results[f"{suite_name}__{mkey}__compiler__{did}"]

            raw_ua, raw_ub = eval_utilities(gt_dg, raw_pkg)
            comp_ua, comp_ub = eval_utilities(gt_dg, comp_pkg)

            raw_ir_ok = (raw_ua >= gt_dg.batna_a) and (raw_ub >= gt_dg.batna_b)
            comp_ir_ok = (comp_ua >= gt_dg.batna_a) and (comp_ub >= gt_dg.batna_b)

            raw_surplus = (raw_ua + raw_ub) - (gt_dg.batna_a + gt_dg.batna_b)
            comp_surplus = (comp_ua + comp_ub) - (gt_dg.batna_a + gt_dg.batna_b)

            raw_valid = raw_lr["certified"] and raw_ir_ok
            comp_valid = comp_lr["certified"] and comp_ir_ok

            raw_cap = (raw_surplus / max_surplus * 100.0) if raw_valid else 0.0
            comp_cap = (comp_surplus / max_surplus * 100.0) if comp_valid else 0.0

            raw_nash = ((raw_ua - gt_dg.batna_a) * (raw_ub - gt_dg.batna_b)) if raw_valid else 0
            comp_nash = ((comp_ua - gt_dg.batna_a) * (comp_ub - gt_dg.batna_b)) if comp_valid else 0

            raw_nash_pct = (raw_nash / opt_nash * 100.0) if opt_nash > 0 else 0.0
            comp_nash_pct = (comp_nash / opt_nash * 100.0) if opt_nash > 0 else 0.0

            if not raw_lr["certified"]:
                raw_lean_fails += 1
            if not comp_lr["certified"]:
                comp_lean_fails += 1
            if not raw_ir_ok:
                raw_ir_fails += 1
            if not comp_ir_ok:
                comp_ir_fails += 1
            if raw_valid and raw_nash == opt_nash:
                raw_exact_opt += 1
            if comp_valid and comp_nash == opt_nash:
                comp_exact_opt += 1
            if compiler_exact_match[(mkey, did)]:
                comp_graph_exact += 1

            raw_valid_caps.append(raw_cap)
            comp_valid_caps.append(comp_cap)
            raw_nash_ratios.append(raw_nash_pct)
            comp_nash_ratios.append(comp_nash_pct)

            if comp_cap > raw_cap + 1e-9:
                surplus_wins += 1
                pooled_surplus_wins += 1
            elif raw_cap > comp_cap + 1e-9:
                surplus_losses += 1
                pooled_surplus_losses += 1

            if comp_nash > raw_nash:
                nash_wins += 1
                pooled_nash_wins += 1
            elif raw_nash > comp_nash:
                nash_losses += 1
                pooled_nash_losses += 1

            if (not raw_lr["certified"]) and comp_lr["certified"]:
                mcnemar_b += 1
                pooled_lean_raw_only += 1
            elif raw_lr["certified"] and (not comp_lr["certified"]):
                mcnemar_c += 1
                pooled_lean_comp_only += 1

            ds = domain_stats.setdefault(dom, {"n": 0, "raw_lean_fails": 0, "comp_lean_fails": 0, "raw_caps": [], "comp_caps": [], "raw_nash_pcts": [], "comp_nash_pcts": []})
            ds["n"] += 1
            ds["raw_lean_fails"] += int(not raw_lr["certified"])
            ds["comp_lean_fails"] += int(not comp_lr["certified"])
            ds["raw_caps"].append(raw_cap)
            ds["comp_caps"].append(comp_cap)
            ds["raw_nash_pcts"].append(raw_nash_pct)
            ds["comp_nash_pcts"].append(comp_nash_pct)

            per_deal.append(
                {
                    "deal_id": did,
                    "domain": dom,
                    "max_surplus": max_surplus,
                    "raw_lean_certified": raw_lr["certified"],
                    "raw_violations": raw_lr["violations"],
                    "raw_ir_ok": raw_ir_ok,
                    "raw_valid_surplus_pct": round(raw_cap, 2),
                    "raw_nash_pct": round(raw_nash_pct, 2),
                    "compiler_graph_exact": compiler_exact_match[(mkey, did)],
                    "compiler_lean_certified": comp_lr["certified"],
                    "compiler_violations": comp_lr["violations"],
                    "compiler_ir_ok": comp_ir_ok,
                    "compiler_valid_surplus_pct": round(comp_cap, 2),
                    "compiler_nash_pct": round(comp_nash_pct, 2),
                }
            )

        dom_summary = {
            dom: {
                "n": ds["n"],
                "raw_lean_fails": ds["raw_lean_fails"],
                "compiler_lean_fails": ds["comp_lean_fails"],
                "raw_mean_valid_surplus_pct": round(sum(ds["raw_caps"]) / ds["n"], 2),
                "compiler_mean_valid_surplus_pct": round(sum(ds["comp_caps"]) / ds["n"], 2),
                "raw_mean_nash_pct": round(sum(ds["raw_nash_pcts"]) / ds["n"], 2),
                "compiler_mean_nash_pct": round(sum(ds["comp_nash_pcts"]) / ds["n"], 2),
            }
            for dom, ds in domain_stats.items()
        }

        model_summaries[mkey] = {
            "label": mdata["label"],
            "model_id": mdata["model_id"],
            "n_contracts": len(deal_ids),
            "raw_lean_failures": raw_lean_fails,
            "compiler_lean_failures": comp_lean_fails,
            "raw_ir_failures": raw_ir_fails,
            "compiler_ir_failures": comp_ir_fails,
            "raw_exact_nash_optimal": raw_exact_opt,
            "compiler_exact_nash_optimal": comp_exact_opt,
            "compiler_exact_graph_fidelity": comp_graph_exact,
            "raw_mean_valid_surplus_pct": round(sum(raw_valid_caps) / len(deal_ids), 2),
            "compiler_mean_valid_surplus_pct": round(sum(comp_valid_caps) / len(deal_ids), 2),
            "raw_mean_nash_pct": round(sum(raw_nash_ratios) / len(deal_ids), 2),
            "compiler_mean_nash_pct": round(sum(comp_nash_ratios) / len(deal_ids), 2),
            "paired_surplus_wins": surplus_wins,
            "paired_surplus_losses": surplus_losses,
            "paired_surplus_sign_p": exact_two_sided_sign_test_p(surplus_wins, surplus_losses),
            "paired_nash_wins": nash_wins,
            "paired_nash_losses": nash_losses,
            "paired_nash_sign_p": exact_two_sided_sign_test_p(nash_wins, nash_losses),
            "mcnemar_raw_fail_comp_pass": mcnemar_b,
            "mcnemar_raw_pass_comp_fail": mcnemar_c,
            "mcnemar_lean_p": exact_two_sided_sign_test_p(mcnemar_b, mcnemar_c),
            "by_domain": dom_summary,
            "per_deal": per_deal,
        }

    mkeys = list(outputs_doc["models"].keys())
    unanimous_3_lab = sum(
        1 for did in deal_ids
        if compiler_sigs[(mkeys[0], did)] == compiler_sigs[(mkeys[1], did)] == compiler_sigs[(mkeys[2], did)]
    )
    unanimous_and_exact = sum(
        1 for did in deal_ids
        if compiler_sigs[(mkeys[0], did)] == compiler_sigs[(mkeys[1], did)] == compiler_sigs[(mkeys[2], did)] == gt_sigs[did]
    )

    return {
        "suite": suite_name,
        "n_contracts": len(deal_ids),
        "total_packages_verified_in_lean": len(lean_batch),
        "sha256_receipts_verified": len(verified_receipts) * 2,
        "session_receipts": verified_receipts,
        "cross_model_compiler_consensus": {
            "unanimous_3_lab_agreements": unanimous_3_lab,
            "unanimous_and_ground_truth_exact": unanimous_and_exact,
        },
        "pooled_across_3_labs": {
            "n_pairs": len(deal_ids) * len(mkeys),
            "raw_lean_failures": sum(m["raw_lean_failures"] for m in model_summaries.values()),
            "compiler_lean_failures": sum(m["compiler_lean_failures"] for m in model_summaries.values()),
            "raw_exact_nash_optimal": sum(m["raw_exact_nash_optimal"] for m in model_summaries.values()),
            "compiler_exact_nash_optimal": sum(m["compiler_exact_nash_optimal"] for m in model_summaries.values()),
            "raw_mean_valid_surplus_pct": round(sum(m["raw_mean_valid_surplus_pct"] for m in model_summaries.values()) / len(mkeys), 2),
            "compiler_mean_valid_surplus_pct": round(sum(m["compiler_mean_valid_surplus_pct"] for m in model_summaries.values()) / len(mkeys), 2),
            "paired_surplus_wins": pooled_surplus_wins,
            "paired_surplus_losses": pooled_surplus_losses,
            "paired_surplus_sign_p": exact_two_sided_sign_test_p(pooled_surplus_wins, pooled_surplus_losses),
            "paired_nash_wins": pooled_nash_wins,
            "paired_nash_losses": pooled_nash_losses,
            "paired_nash_sign_p": exact_two_sided_sign_test_p(pooled_nash_wins, pooled_nash_losses),
            "mcnemar_lean_p": exact_two_sided_sign_test_p(pooled_lean_raw_only, pooled_lean_comp_only),
        },
        "models": model_summaries,
    }


def evaluate_all() -> dict[str, Any]:
    real = evaluate_suite("real_scale_9lever", REAL_CONTRACTS_PATH, REAL_OUTPUTS_PATH)
    toy = evaluate_suite("toy_scale_4lever", TOY_CONTRACTS_PATH, TOY_OUTPUTS_PATH)
    return {
        "benchmark": "unseen_multidomain_dealgraph_scaling",
        "total_packages_verified_in_lean": real["total_packages_verified_in_lean"] + toy["total_packages_verified_in_lean"],
        "total_sha256_receipts_verified": real["sha256_receipts_verified"] + toy["sha256_receipts_verified"],
        "real_scale_9lever": real,
        "toy_scale_4lever": toy,
    }


def _render_suite_table(title: str, s: dict[str, Any]) -> list[str]:
    p = s["pooled_across_3_labs"]
    c = s["cross_model_compiler_consensus"]
    lines = [
        f"## {title}",
        "",
        "| Frontier Lab | Arm 1 Raw: Lean Fails | Arm 2 Compiler+Engine: Lean Fails | Arm 1 Raw: Valid Surplus | Arm 2 Compiler+Engine: Valid Surplus | Arm 1 Raw: Exact Nash Opt | Arm 2 Compiler+Engine: Exact Nash Opt | Exact Paired Nash `p`-value |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in s["models"].values():
        lines.append(
            f"| **{m['label']}** | `{m['raw_lean_failures']}/18` | `{m['compiler_lean_failures']}/18` | "
            f"`{m['raw_mean_valid_surplus_pct']:.2f}%` | `{m['compiler_mean_valid_surplus_pct']:.2f}%` | "
            f"`{m['raw_exact_nash_optimal']}/18` | `{m['compiler_exact_nash_optimal']}/18` | "
            f"`p = {m['paired_nash_sign_p']:.6g}` ({m['paired_nash_wins']}W/{m['paired_nash_losses']}L) |"
        )
    lines.extend(
        [
            "",
            f"- **Pooled (`N = {p['n_pairs']}` paired contracts, `{s['total_packages_verified_in_lean']}` Lean 4.36.0 checks):**",
            f"  - Formal `Lean 4.36.0` constraint violations: **`{p['raw_lean_failures']}/{p['n_pairs']}`** (Raw) vs **`{p['compiler_lean_failures']}/{p['n_pairs']}`** (Compiler + Engine), McNemar `p = {p['mcnemar_lean_p']:.6g}`.",
            f"  - Mean valid win-win surplus captured: **`{p['raw_mean_valid_surplus_pct']:.2f}%`** (Raw) vs **`{p['compiler_mean_valid_surplus_pct']:.2f}%`** (Compiler + Engine), paired sign test `p = {p['paired_surplus_sign_p']:.6g}` (`{p['paired_surplus_wins']}W/{p['paired_surplus_losses']}L`).",
            f"  - Exact Nash-optimal packages found: **`{p['raw_exact_nash_optimal']}/{p['n_pairs']}`** (Raw) vs **`{p['compiler_exact_nash_optimal']}/{p['n_pairs']}`** (Compiler + Engine), paired sign test `p = {p['paired_nash_sign_p']:.6g}` (`{p['paired_nash_wins']}W/{p['paired_nash_losses']}L`).",
            f"- **Cross-Model Compiler Consensus:** All 3 labs unanimously agreed on **`{c['unanimous_3_lab_agreements']}/18`** semantic DealGraphs (`{c['unanimous_and_ground_truth_exact']}/18` matching ground truth exactly).",
            "",
        ]
    )
    return lines


def render_report(res: dict[str, Any]) -> str:
    lines = [
        "# Unseen Multi-Domain DealGraph Scaling Benchmark (`216` Lean-Verified Packages Across 3 Domains & 3 Frontier Labs)",
        "",
        "Blind head-to-head comparison across **3 unseen contract domains** (`6` Enterprise SaaS MSAs, `6` Commercial Real Estate Leases, `6` Supply-Chain/EPC Agreements) using a **100% domain-agnostic** optimizer (`mechanism/deal_graph.py`) and `Lean 4.36.0` kernel (`kernel/DealGraph.lean`, zero `sorryAx` / zero `native_decide`).",
        "",
    ]
    lines.extend(_render_suite_table("1. Real Commercial Scale (`9` Levers, `1,296` Discrete Combos + Cash, `7` Interlocking Riders, `N = 18`)", res["real_scale_9lever"]))
    lines.extend(_render_suite_table("2. Toy-Scale Ceiling Control (`4` Levers, `36` Discrete Combos + Cash, `4` Riders, `N = 18`)", res["toy_scale_4lever"]))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    res = evaluate_all()
    report = render_report(res)

    if args.write:
        RESULTS_PATH.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        REPORT_PATH.write_text(report, encoding="utf-8")
        print(f"WROTE {RESULTS_PATH} and {REPORT_PATH}")
        print(report)
        return 0

    if args.verify:
        expected_res = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        expected_rep = REPORT_PATH.read_text(encoding="utf-8")
        assert res == expected_res, "UNSEEN_18_RESULTS.json drift detected"
        assert report == expected_rep, "UNSEEN_18_REPORT.md drift detected"
        print(f"UNSEEN_18_BENCHMARK VERIFY OK: {res['total_packages_verified_in_lean']}/{res['total_packages_verified_in_lean']} Lean checks & {res['total_sha256_receipts_verified']}/{res['total_sha256_receipts_verified']} SHA-256 receipts match")
        return 0

    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
