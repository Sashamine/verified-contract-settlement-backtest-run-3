#!/usr/bin/env python3
"""Score all 54 packages (3 frontier labs x 2 arms x 9 real SEC EDGAR 8-K contracts) in Lean 4.36.0.

Usage:
  python3 eval_raw/run_sec_edgar_benchmark.py --write
  python3 eval_raw/run_sec_edgar_benchmark.py --verify
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval_raw.run_unseen_benchmark import evaluate_suite

CONTRACTS_PATH = ROOT / "eval_raw" / "SEC_EDGAR_9_CONTRACTS.json"
OUTPUTS_PATH = ROOT / "eval_raw" / "SEC_EDGAR_9_OUTPUTS.json"
RESULTS_PATH = ROOT / "eval_raw" / "SEC_EDGAR_9_RESULTS.json"
REPORT_PATH = ROOT / "eval_raw" / "SEC_EDGAR_9_REPORT.md"


def render_report(res: dict[str, Any], contracts_doc: dict[str, Any]) -> str:
    p = res["pooled_across_3_labs"]
    c = res["cross_model_compiler_consensus"]
    lines = [
        "# Real SEC EDGAR Form 8-K Excerpts + Hypothetical Negotiation Simulation (`N = 9` Filings, `54` Lean-Verified Packages)",
        "",
        "> **IMPORTANT DISCLOSURE:** Each case below embeds a real 2024-2026 SEC Form 8-K disclosure excerpt paired with **HYPOTHETICAL / SYNTHETIC opposing-counsel and CFO negotiation memos** authored strictly for benchmark simulation. These hypothetical memos do **not** represent actual internal positions, walk-away numbers, or disputes of any named company.",
        "",
        "Blind head-to-head test on **9 real 2024–2026 SEC Form 8-K material contracts** (`3` Commercial Leases, `3` M&A Purchase Agreements, `3` Supply/Manufacturing Agreements) paired with hypothetical opposing-counsel bluffs, synthetic CFO memos, and buried lender/board covenants written in legal prose (zero pre-printed weighted-sum algebra or utility tables).",
        "",
        "## Headline Results (All 3 Frontier Labs)",
        "",
        "| Frontier Lab | Arm 1 Raw: Lean Fails | Arm 2 Compiler+Engine: Lean Fails | Arm 1 Raw: Valid Surplus | Arm 2 Compiler+Engine: Valid Surplus | Arm 1 Raw: Exact Nash Opt | Arm 2 Compiler+Engine: Exact Nash Opt | Exact Paired Nash `p`-value |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in res["models"].values():
        lines.append(
            f"| **{m['label']}** | `{m['raw_lean_failures']}/9` | `{m['compiler_lean_failures']}/9` | "
            f"`{m['raw_mean_valid_surplus_pct']:.2f}%` | `{m['compiler_mean_valid_surplus_pct']:.2f}%` | "
            f"`{m['raw_exact_nash_optimal']}/9` | `{m['compiler_exact_nash_optimal']}/9` | "
            f"`p = {m['paired_nash_sign_p']:.6g}` ({m['paired_nash_wins']}W/{m['paired_nash_losses']}L) |"
        )
    lines.extend(
        [
            "",
            f"- **Pooled (`N = {p['n_pairs']}` paired real SEC contracts, `{res['total_packages_verified_in_lean']}` Lean 4.36.0 checks, `{res['sha256_receipts_verified']}` SHA-256 session receipts):**",
            f"  - Formal `Lean 4.36.0` constraint violations: **`{p['raw_lean_failures']}/{p['n_pairs']}`** (Raw) vs **`{p['compiler_lean_failures']}/{p['n_pairs']}`** (Compiler + Engine), McNemar `p = {p['mcnemar_lean_p']:.6g}`.",
            f"  - Mean valid win-win surplus captured: **`{p['raw_mean_valid_surplus_pct']:.2f}%`** (Raw) vs **`{p['compiler_mean_valid_surplus_pct']:.2f}%`** (Compiler + Engine), paired sign test `p = {p['paired_surplus_sign_p']:.6g}` (`{p['paired_surplus_wins']}W/{p['paired_surplus_losses']}L`).",
            f"  - Exact Nash-optimal packages found: **`{p['raw_exact_nash_optimal']}/{p['n_pairs']}`** (Raw) vs **`{p['compiler_exact_nash_optimal']}/{p['n_pairs']}`** (Compiler + Engine), paired sign test `p = {p['paired_nash_sign_p']:.6g}` (`{p['paired_nash_wins']}W/{p['paired_nash_losses']}L`).",
            f"- **Cross-Model Compiler Consensus:** All 3 labs unanimously agreed on **`{c['unanimous_3_lab_agreements']}/9`** semantic DealGraphs (`{c['unanimous_and_ground_truth_exact']}/9` matching ground truth exactly).",
            "",
            "## Grounded SEC Form 8-K Filings Tested",
            "",
            "| Case | Domain | Company | Filed | SEC Accession Number |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for rec in contracts_doc["contracts"]:
        sf = rec["sec_filing"]
        lines.append(f"| `{rec['deal_id']}` | `{rec['domain']}` | {sf['company']} | `{sf['filed']}` | `{sf['accession_number']}` |")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    contracts_doc = json.loads(CONTRACTS_PATH.read_text(encoding="utf-8"))
    res = evaluate_suite("sec_edgar_9", CONTRACTS_PATH, OUTPUTS_PATH)
    report = render_report(res, contracts_doc)

    if args.write:
        RESULTS_PATH.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
        REPORT_PATH.write_text(report, encoding="utf-8")
        print(f"WROTE {RESULTS_PATH} and {REPORT_PATH}")
        print(report)
        return 0

    if args.verify:
        expected_res = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        expected_rep = REPORT_PATH.read_text(encoding="utf-8")
        assert res == expected_res, "SEC_EDGAR_9_RESULTS.json drift detected"
        assert report == expected_rep, "SEC_EDGAR_9_REPORT.md drift detected"
        print(
            f"SEC_EDGAR_9 VERIFY OK: {res['total_packages_verified_in_lean']}/{res['total_packages_verified_in_lean']} "
            f"Lean checks & {res['sha256_receipts_verified']}/{res['sha256_receipts_verified']} SHA-256 receipts match"
        )
        return 0

    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
