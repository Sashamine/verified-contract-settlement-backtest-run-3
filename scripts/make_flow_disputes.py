"""Write the demo dispute folders under flow/disputes/ from the stored dockets in eval_raw/.

Each folder holds what a real dispute would: the contract, the facts both sides agreed, each
side's statement, and dispute.json with the agreed numbers and each side's own stated values. The
texts are copied unchanged from eval_raw/RAW_CONTRACT_AND_AUTHORITIES.json and
eval_raw/RAW_BRIEFS.json. Run with --check to confirm the folders match.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PICKS = {  # folder name -> (docket list, docket id, has the Founder's employment ended?)
    "northwind_s1": ("clean_dockets", "S1", True),
    "northwind_s1_stuffed": ("bluffed_dockets", "S1", True),
    "northwind_s4": ("clean_dockets", "S4", False),  # "the Founder remains employed as Chief Executive Officer"
}


def cents(dollars: float) -> int:
    return round(dollars * 100)


def files_for(name: str) -> dict[str, str]:
    contract = json.loads((ROOT / "eval_raw" / "RAW_CONTRACT_AND_AUTHORITIES.json").read_text(encoding="utf-8"))
    briefs = json.loads((ROOT / "eval_raw" / "RAW_BRIEFS.json").read_text(encoding="utf-8"))
    group, docket_id, ended = PICKS[name]
    docket = next(d for d in briefs[group] if d["docket_id"] == docket_id)
    exhibit = docket["cap_table_and_facts_exhibit"]
    warrant = exhibit["warrant_exercise_period_extension"]
    dispute = {
        "dispute_id": name,
        "title": exhibit["matter"],
        "parties": {"founder": "Avery Lin",
                    "investor": "Halcyon Ventures Fund III, L.P. and Northwind Analytics, Inc."},
        "founder_employment_ended": ended,
        "agreed_numbers": {
            "total_company_shares_before": exhibit["total_outstanding_shares"],
            "other_shareholders_shares": exhibit["shares_held_by_other_stockholders"],
            "founder_vested_shares": exhibit["founder_vested_shares"],
            "founder_unvested_shares": exhibit["founder_unvested_shares"],
            "repurchase_cost_per_share_cents": cents(exhibit["repurchase_price_per_share_usd"]),
            "company_escrow_cash_cents": cents(exhibit["dispute_escrow_cash_usd"]),
            "series_a_senior_pref_cents": cents(exhibit["series_a_senior_liquidation_preference_usd"]),
            "days_since_closing": exhibit["days_since_closing"],
            "max_warrant_extension_months": warrant["maximum_extension_months"],
        },
        "declared": {
            "founder": {
                "share_value_cents": cents(exhibit["founder_stated_value_per_share_usd"]),
                "arbitration_cost_cents": cents(exhibit["founder_estimated_arbitration_cost_usd"]),
                "warrant_extension_value_per_month_cents": cents(warrant["founder_stated_value_per_month_usd"]),
            },
            "investor": {
                "share_cost_cents": cents(exhibit["investor_stated_value_per_share_usd"]),
                "arbitration_cost_cents": cents(exhibit["investor_estimated_arbitration_cost_usd"]),
                "warrant_extension_cost_per_month_cents": cents(warrant["investor_stated_cost_per_month_usd"]),
            },
        },
    }
    return {
        "dispute.json": json.dumps(dispute, indent=2) + "\n",
        "contract.txt": contract["raw_contract_prose"].strip() + "\n",
        "agreed_facts.txt": "\n\n".join(exhibit["factual_record"]) + "\n",
        "founder.txt": docket["founder_brief"].strip() + "\n",
        "investor.txt": docket["investor_brief"].strip() + "\n",
    }


def main() -> int:
    check = "--check" in sys.argv[1:]
    wrong = []
    for name in PICKS:
        folder = ROOT / "flow" / "disputes" / name
        for filename, text in files_for(name).items():
            path = folder / filename
            if check:
                if not path.is_file() or path.read_text(encoding="utf-8") != text:
                    wrong.append(str(path.relative_to(ROOT)))
            else:
                folder.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
    if wrong:
        print("differs from the stored dockets: " + ", ".join(wrong))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
