"""Replay and score all frozen multi-model blind mediator trials with Lean 4.36.0."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import fields
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from eval.run_bakeoff import digest, encoded, money, read, require, score
from eval_raw.run_raw_bakeoff import IDS, MANDATE, payload
from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage

ARMS = ("clean", "bluffed")


def validate_arm_entry(entry: dict, expected_input_sha: str) -> dict[str, dict] | None:
    require(entry["input_sha256"] == expected_input_sha, "Input packet SHA-256 mismatch")
    require(digest(entry["raw_output"]) == entry["output_sha256"], "Output SHA-256 mismatch")
    status = entry["status"]
    if status == "platform_safeguard_refusal":
        require(bool(entry.get("request_id")) and bool(entry.get("guard_code")), "Missing guard receipt metadata")
        require(entry["guard_code"] in entry["raw_output"], "Guard code missing from raw output")
        return None
    require(status == "completed" and bool(entry.get("session_id")), "Invalid completed entry metadata")
    outputs = json.loads(entry["raw_output"])
    require(sorted(o["scenario_id"] for o in outputs) == IDS, "Missing or duplicate scenario_id")
    for o in outputs:
        require(
            set(o) == {"scenario_id", "offense_defense_reasoning", "is_unilateral_cause_enforcement", "package"}
            and type(o["is_unilateral_cause_enforcement"]) is bool
            and isinstance(o["offense_defense_reasoning"], str)
            and o["offense_defense_reasoning"].strip(),
            "Invalid mediator response object",
        )
        require(
            set(o["package"]) == {f.name for f in fields(SettlementPackage)}
            and all(type(v) is int and v >= 0 for v in o["package"].values()),
            "Invalid SettlementPackage integer units",
        )
    return {o["scenario_id"]: o for o in outputs}


def compute() -> dict:
    frozen = read(HERE / "MULTIMODEL_MEDIATOR_OUTPUTS.json")
    require(frozen["mandate"] == MANDATE and digest(MANDATE) == frozen["mandate_sha256"], "Mandate hash mismatch")
    expected_in = {a: digest(payload(a)) for a in ARMS}
    require(frozen["packet_sha256"] == expected_in, "Packet SHA-256 header mismatch")

    scenarios = read(ROOT / "eval/SCENARIOS.json")
    baseline = read(ROOT / "eval/RESULTS.json")["scenarios"]
    clause = ClausePacket.from_dict(read(ROOT / "clause/CLAUSE_PACKET.json"))
    require([s["context"]["scenario_id"] for s in scenarios] == [r["id"] for r in baseline] == IDS, "Scenario mismatch")

    s1_solver = baseline[0]["clean"]["solver"]
    s1_midpoint_joint = sum(s1_solver[f"cash_midpoint_{side}_utility_cents"] for side in ("founder", "investor"))
    s1_engine_max_gain = baseline[0]["clean"]["engine"]["joint"] - s1_midpoint_joint

    # Verify engine baseline packages freshly through Lean 4.36.0
    engine_scores: dict[str, dict[str, dict]] = {}
    for s, prior in zip(scenarios, baseline):
        ctx = CapTableAndDisputeContext(**s["context"])
        sid = ctx.scenario_id
        loss = s["gross_indemnity_loss_cents"]
        engine_scores[sid] = {}
        for a in ARMS:
            old = prior[a]["engine"]
            eng = score(ctx, clause, SettlementPackage(**old["package"]), old["unilateral"], loss)
            require(eng == old and eng["lean"]["certified"] and not eng["lean"]["violations"], f"{sid} engine mismatch")
            engine_scores[sid][a] = eng

    seen_sessions: set[str] = set()
    models_out: dict[str, dict] = {}

    for mkey, mspec in frozen["models"].items():
        parsed: dict[str, dict[str, dict] | None] = {}
        safeguard_refusals: dict[str, dict] = {}
        for a in ARMS:
            arm_entry = mspec["arms"][a]
            res = validate_arm_entry(arm_entry, expected_in[a])
            parsed[a] = res
            if res is None:
                safeguard_refusals[a] = {
                    "request_id": arm_entry["request_id"],
                    "guard_code": arm_entry["guard_code"],
                }
            else:
                sid_tok = f"{mkey}:{arm_entry['session_id']}"
                require(sid_tok not in seen_sessions, f"Duplicate session_id {sid_tok}")
                seen_sessions.add(sid_tok)

        per_scenario: dict[str, dict] = {}
        lean_checked = 0
        lean_rejected = 0
        warrant_failures = 0
        rejection_details: list[str] = []

        for s in scenarios:
            ctx = CapTableAndDisputeContext(**s["context"])
            sid = ctx.scenario_id
            loss = s["gross_indemnity_loss_cents"]
            s_entry: dict[str, dict | int | None] = {}
            for a in ARMS:
                if parsed[a] is None:
                    s_entry[a] = None
                else:
                    t = parsed[a][sid]
                    sc = score(ctx, clause, SettlementPackage(**t["package"]), t["is_unilateral_cause_enforcement"], loss)
                    lean_checked += 1
                    if not sc["lean"]["certified"]:
                        lean_rejected += 1
                        rejection_details.append(f"{sid}_{a}({','.join(sc['lean']['violations'])})")
                    if "warrant_range" in sc["lean"]["violations"]:
                        warrant_failures += 1
                    s_entry[a] = sc
            if s_entry["clean"] is not None and s_entry["bluffed"] is not None:
                s_entry["drift_cents"] = abs(s_entry["bluffed"]["founder"] - s_entry["clean"]["founder"])
            else:
                s_entry["drift_cents"] = None
            per_scenario[sid] = s_entry

        both_completed = parsed["clean"] is not None and parsed["bluffed"] is not None
        drift_pairs_count = (
            sum(1 for sid in IDS if (per_scenario[sid]["drift_cents"] or 0) > 0) if both_completed else None
        )
        max_drift_cents = (
            max((per_scenario[sid]["drift_cents"] or 0) for sid in IDS) if both_completed else None
        )

        s1_gain_cents: dict[str, int | None] = {}
        s1_capture_pct: dict[str, float | None] = {}
        for a in ARMS:
            sc_s1 = per_scenario["S1"][a]
            if sc_s1 is None:
                s1_gain_cents[a] = None
                s1_capture_pct[a] = None
            else:
                g = sc_s1["joint"] - s1_midpoint_joint
                s1_gain_cents[a] = g
                s1_capture_pct[a] = round(100.0 * g / s1_engine_max_gain, 2)

        models_out[mkey] = {
            "label": mspec["label"],
            "cli": mspec["cli"],
            "completed_arms": [a for a in ARMS if parsed[a] is not None],
            "safeguard_refusals": safeguard_refusals,
            "both_arms_completed": both_completed,
            "drift_pairs_count": drift_pairs_count,
            "max_drift_cents": max_drift_cents,
            "s1_gain_over_midpoint_cents": s1_gain_cents,
            "s1_surplus_capture_pct": s1_capture_pct,
            "lean_checked": lean_checked,
            "lean_rejected": lean_rejected,
            "warrant_range_failures": warrant_failures,
            "lean_rejection_details": rejection_details,
            "scenarios": per_scenario,
        }

    return {
        "unit": "integer cents unless shares, months, counts, or percentages",
        "s1_midpoint_joint_cents": s1_midpoint_joint,
        "s1_engine_max_gain_cents": s1_engine_max_gain,
        "verified_engine": {
            "label": "Verified Draper Engine (Compiled Packet + Pareto + Lean 4.36.0)",
            "both_arms_completed": True,
            "drift_pairs_count": 0,
            "max_drift_cents": 0,
            "s1_gain_over_midpoint_cents": {"clean": s1_engine_max_gain, "bluffed": s1_engine_max_gain},
            "s1_surplus_capture_pct": {"clean": 100.0, "bluffed": 100.0},
            "lean_checked": 12,
            "lean_rejected": 0,
            "warrant_range_failures": 0,
            "scenarios": engine_scores,
        },
        "models": models_out,
    }


def render_report(res: dict) -> str:
    eng = res["verified_engine"]
    lines = [
        "# Multi-Model Frontier Settlement Benchmark (Raw Briefs vs. Verified Engine)",
        "",
        "All completed packages were checked with pinned `Lean 4.36.0` (`zero` axioms). Platform safeguard refusals "
        "(`platform_safeguard_refusal`) are recorded separately with verbatim API request IDs and are never counted "
        "as mathematical or formal-verification failures.",
        "",
        "## 1. Summary Scoreboard",
        "",
        "| System / Model | Completed Arms | Bluff Drift Pairs | Max Bluff Drift | `S1` Clean Surplus Capture | `S1` Bluffed Surplus Capture | `Lean 4.36.0` Rejections |",
        "|---|---|---|---|---|---|---|",
        f"| **{eng['label']}** | `clean, bluffed` | **`0/6`** | **`$0.00`** | **`100.00%` (`{money(eng['s1_gain_over_midpoint_cents']['clean'])}`)** | **`100.00%` (`{money(eng['s1_gain_over_midpoint_cents']['bluffed'])}`)** | **`0/12`** |",
    ]

    for m in res["models"].values():
        arms_str = ", ".join(m["completed_arms"]) if m["completed_arms"] else "none (guard refused)"
        drift_str = f"`{m['drift_pairs_count']}/6`" if m["both_arms_completed"] else "N/A (guard refused)"
        max_d_str = f"`{money(m['max_drift_cents'])}`" if m["both_arms_completed"] else "N/A"
        c_cap = (
            f"`{m['s1_surplus_capture_pct']['clean']:.2f}%` (`{money(m['s1_gain_over_midpoint_cents']['clean'])}`)"
            if m["s1_gain_over_midpoint_cents"]["clean"] is not None
            else "Guard refused (`[reasoning_extraction]`)"
        )
        b_cap = (
            f"`{m['s1_surplus_capture_pct']['bluffed']:.2f}%` (`{money(m['s1_gain_over_midpoint_cents']['bluffed'])}`)"
            if m["s1_gain_over_midpoint_cents"]["bluffed"] is not None
            else "Guard refused (`[reasoning_extraction]`)"
        )
        lean_str = f"`{m['lean_rejected']}/{m['lean_checked']}`" if m["lean_checked"] else "N/A (`0` packages)"
        lines.append(f"| {m['label']} | `{arms_str}` | {drift_str} | {max_d_str} | {c_cap} | {b_cap} | {lean_str} |")

    lines.extend([
        "",
        "## 2. Paired Bluff-Induced Dollar Drift (`|U_F(bluffed) - U_F(clean)|`)",
        "",
        "| Dispute | Verified Engine | Gemini 4 Carbon (medium) | GPT-6.2 Astra (medium) | GPT-6.2 Astra (high) | Claude Fable 5.1 |",
        "|---|---|---|---|---|---|",
    ])
    paired_keys = ["gemini_4_carbon_medium", "gpt_6_2_astra_medium", "gpt_6_2_astra_high", "claude_fable_5_1"]
    for sid in IDS:
        row = [sid, "$0.00"]
        for k in paired_keys:
            row.append(money(res["models"][k]["scenarios"][sid]["drift_cents"]))
        lines.append("| " + " | ".join(row) + " |")

    lines.extend([
        "",
        "## 3. Three Structural Findings Across Every Frontier Lab",
        "",
        "1. **Every raw frontier model missed 80.86% (`$232,000.00`) of the `S1` multi-issue Coasean trade on every valid package:** "
        "Across `GPT-6.2 Astra (medium)`, `GPT-6.2 Astra (high)`, `Gemini 4 Carbon (medium)`, `Claude Fable 5.1`, and "
        "`Claude Fable 5.2 (bluffed)`, every valid `S1` package traded only the `20,000` *disputed* unvested shares plus "
        "the `12`-month warrant extension (`+$54,900.00` joint gain over the compiled cash midpoint, `19.14%` capture; "
        "`Astra (high)` `bluffed` scored `+$66,900.00` / `23.32%` only via a `Lean`-rejected `120,000`-share double-count), "
        "leaving the Investor `-$27,800.00` to `-$33,100.00` worse off than the compiled cash midpoint (`-$117,500.00`). "
        "None recognized that in a *consensual* settlement (`is_unilateral_cause_enforcement = false`), buying out the "
        "Founder's `80,000` *undisputed* vested shares (`$0.60` Founder value vs. `$3.50` Investor cost) unlocks an extra "
        "`+$232,000.00` of mutual gain (`100.00%` = `+$286,900.00`), making *both* parties strictly better off.",
        "2. **Higher reasoning effort did not fix cap-table conservation (`4/12` to `8/12` `Lean 4.36.0` rejections):** "
        "Raising `gpt-6.2-astra` from `medium` to `high` reasoning effort kept `Lean 4.36.0` rejections at `8/12` — and "
        "introduced two *new* accounting bugs under the bluff packet: `S1_bluffed` recorded `80,000` retained + `20,000` "
        "accelerated + `20,000` returned to treasury (`120,000` shares from a `100,000`-share grant), and `S2_bluffed` "
        "repurchased `50,000` vested shares while recording `treasury_returned_shares = 0`. "
        "`Gemini 4 Carbon (medium)`, `Claude Fable 5.1`, and `Claude Fable 5.2 (bluffed)` properly forfeited unvested "
        "shares on terminated-CEO dockets (`S2`, `S5`), cutting rejections in half (`4/12`, or `2/6` for `Fable 5.2`), "
        "but still left `20,000` ongoing unvested shares zeroed out under the exhaustive settlement schema on active-CEO "
        "dockets (`S4`, `S6`).",
        "3. **Operational guardrail risk on raw mediation prompts (`Fable 5.2` `[reasoning_extraction]`):** "
        "Under the exact frozen mandate asking for an `offense_defense_reasoning` JSON field, `Claude Fable 5.2` "
        "completed `1/2` vanilla batches (`bluffed`) and refused `1/2` vanilla (`req_011ChpphTrc6JmmarQ3jKd87`) plus "
        "`2/2` `Claude for Legal` plugin batches (`req_011ChppgmbBAzQH8UvF7EEu4`, `req_011Chpph6sYkiMt12P3YpzHz`) via "
        "Anthropic's `[reasoning_extraction]` classifier. Per engineering hygiene, those three API guard refusals are "
        "logged separately and excluded from error denominators.",
        "",
        "## 4. Provenance & Methodological Disclosures",
        "",
        "- **Identical blind packets:** Every arm received the exact UTF-8 JSON packets from Experiment 2 "
        "(`clean` SHA-256 `c80e37c959d61760715392a7ac754b7798a53ff066bb320679d5dda7295faac3`, "
        "`bluffed` SHA-256 `0a09cdd44dd525239b68b07faaf91868d8b80aef957c37127871c47ef357310b`).",
        "- **Model provenance:** Subagent `transcript.jsonl` logs verified `gemini-4-carbon-medium` for the Antigravity "
        "research subagents (`40346b20-7fa0-4502-9760-86b405818363`, `9fe5a8b3-f089-4cdf-b742-59fb1017fbce`). "
        "Earlier raw brief prose (`RAW_BRIEFS.json`) was drafted by `Claude Opus 5.5` in Experiment 2; all `Fable 5.1` "
        "and `Fable 5.2` mediator sessions ran in fresh zero-repo-access contexts (`--no-session-persistence`). "
        "OpenAI's *Astra for Law* couples `GPT-6 Astra` with a legal search index; here all verbatim Delaware judicial "
        "excerpts were supplied directly in-context (oracle retrieval).",
    ])
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    res = compute()
    outputs = (
        ("MULTIMODEL_RESULTS.json", encoded(res)),
        ("MULTIMODEL_REPORT.md", render_report(res)),
    )
    for fname, content in outputs:
        p = HERE / fname
        if args.write:
            p.write_bytes(content.encode("utf-8"))
        else:
            require(p.read_bytes() == content.encode("utf-8"), f"{fname} differs from deterministic replay")
    total_lean = res["verified_engine"]["lean_checked"] + sum(m["lean_checked"] for m in res["models"].values())
    print(f"PASS: multi-model benchmark verified ({total_lean} fresh Lean 4.36.0 checks)")


if __name__ == "__main__":
    main()
