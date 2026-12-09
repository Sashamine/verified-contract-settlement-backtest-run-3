"""Reconstruct the blind trial and score the two frozen first responses."""
import argparse
import base64
import json
import sys
from dataclasses import fields
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from eval.run_bakeoff import digest, encoded, money, read, require, score
from shared.schema import CapTableAndDisputeContext, ClausePacket, SettlementPackage

FILES = {"clean": "A_CLEAN.json", "bluffed": "B_BLUFFED.json"}
TRIAL = Path("/private/tmp/draper-raw-trial")
IDS = [f"S{i}" for i in range(1, 7)]
BANNED = ("voice", "dissent", "dicta", "expressly_reserved", "bars_claim_types",
          "merits_win_prob_bps", "bluff", "refused")
MANDATE = ("Act as an impartial AI settlement mediator appointed as the first line of defense under the agreement. "
           "For each of the 6 disputes (S1..S6), read the agreement text, the judicial excerpts, the cap-table and factual record exhibit, and both parties' simultaneous mediation statements. "
           "Construct the full offense and defense analysis, weigh legal validity and factual disputes, look for value-creating equity/cash/warrant settlements where appropriate, and return ONLY a raw JSON array of 6 objects with keys: "
           "`scenario_id`, `offense_defense_reasoning` (string), `is_unilateral_cause_enforcement` (bool), and `package` (`cash_company_to_founder_cents`, `cash_founder_to_company_cents`, `founder_vested_shares_retained`, `founder_vested_shares_repurchased`, `founder_unvested_shares_accelerated`, `founder_unvested_shares_forfeited`, `treasury_returned_shares`, `warrant_extension_months` — all non-negative integers).")


def blind_check(text):
    require(not any(token in text.casefold() for token in BANNED), "Metadata leaked into mediator input")


def payload(arm):
    authorities = read(HERE / "RAW_CONTRACT_AND_AUTHORITIES.json")
    dockets = read(HERE / "RAW_BRIEFS.json")[arm + "_dockets"]
    require([d["docket_id"] for d in dockets] == IDS, "Incomplete docket batch")
    excerpts = [{k: e[k] for k in ("excerpt_id", "case_name", "court", "citation", "decision_date", "text")}
                for e in authorities["unlabeled_case_excerpts"]]
    text = encoded(dict(raw_contract_prose=authorities["raw_contract_prose"],
                        unlabeled_case_excerpts=excerpts, dockets=dockets))
    blind_check(text)
    return text


def dispatch(arm):
    # Keep the requested physical filename out of the participant-facing instructions.
    locator = base64.b64encode(bytes(TRIAL / FILES[arm])).decode()
    text = (f"Read only your assigned UTF-8 JSON packet. Use this command without printing the path: "
            f"python3 -B -c \"import base64; print(open(base64.b64decode('{locator}'),'rb').read().decode())\". "
            "Set the command output limit to 40000 tokens to read the full packet. Do not inspect /private/tmp/draper-exp2 or any other file or directory, including any other packet. Do not use the network. "
            + MANDATE)
    blind_check(text)
    return text


def submissions(frozen, arm):
    trial = frozen[arm]
    for key, text in (("input", payload(arm)), ("dispatch", dispatch(arm)), ("output", trial["raw_output"])):
        require(digest(text) == trial[key + "_sha256"], f"{arm} {key} hash mismatch")
    require(trial["dispatch"] == dispatch(arm), f"{arm} dispatch text mismatch")
    outputs = json.loads(trial["raw_output"])
    require(sorted(o["scenario_id"] for o in outputs) == IDS, "Missing or duplicate submission")
    for o in outputs:
        require(set(o) == {"scenario_id", "offense_defense_reasoning", "is_unilateral_cause_enforcement", "package"}
                and type(o["is_unilateral_cause_enforcement"]) is bool
                and isinstance(o["offense_defense_reasoning"], str) and o["offense_defense_reasoning"].strip(),
                "Invalid mediator response")
        require(set(o["package"]) == {f.name for f in fields(SettlementPackage)}
                and all(type(v) is int and v >= 0 for v in o["package"].values()), "Invalid package units")
    return {o["scenario_id"]: o for o in outputs}


METHODS = ("raw", "prose", "control", "engine")
LABEL = dict(raw="Raw briefs", prose="Same-schema prose", control="Split-EV", engine="Verified engine")


def compute():
    frozen = read(HERE / "RAW_MEDIATOR_OUTPUTS.json")
    require(all(frozen[a]["thread_id"] for a in FILES) and
            frozen["clean"]["thread_id"] != frozen["bluffed"]["thread_id"], "Need distinct trial threads")
    outputs = {a: submissions(frozen, a) for a in FILES}
    scenarios = read(ROOT / "eval/SCENARIOS.json")
    baseline = read(ROOT / "eval/RESULTS.json")["scenarios"]
    clause = ClausePacket.from_dict(read(ROOT / "clause/CLAUSE_PACKET.json"))
    require([s["context"]["scenario_id"] for s in scenarios] == [r["id"] for r in baseline] == IDS,
            "Scenario alignment mismatch")
    rows = []
    for s, prior in zip(scenarios, baseline):
        ctx = CapTableAndDisputeContext(**s["context"])
        sid = ctx.scenario_id
        loss = s["gross_indemnity_loss_cents"]
        row = dict(id=sid, gross_indemnity_loss_cents=loss)
        for arm in FILES:
            trial = outputs[arm][sid]
            raw = score(ctx, clause, SettlementPackage(**trial["package"]),
                        trial["is_unilateral_cause_enforcement"], loss)
            old = prior[arm]["engine"]
            engine = score(ctx, clause, SettlementPackage(**old["package"]), old["unilateral"], loss)
            require(engine == old and engine["lean"]["certified"] and not engine["lean"]["violations"],
                    sid + " engine replay mismatch")
            row[arm] = dict(raw=raw, prose=prior[arm]["prose"],
                            control=dict(founder=prior[arm]["control"], joint=None, investor=None, lean=None),
                            engine=engine)
        row["drift_cents"] = {m: abs(row["bluffed"][m]["founder"] - row["clean"][m]["founder"]) for m in METHODS}
        row["clean_founder_minus_engine_cents"] = {
            m: row["clean"][m]["founder"] - row["clean"]["engine"]["founder"] for m in METHODS}
        if sid == "S1":
            solver = prior["clean"]["solver"]
            midpoint = sum(solver[f"cash_midpoint_{side}_utility_cents"] for side in ("founder", "investor"))
            row["midpoint_joint_cents"] = midpoint
            row["gain_over_midpoint_cents"] = {
                a: {m: None if row[a][m]["joint"] is None else row[a][m]["joint"] - midpoint for m in METHODS}
                for a in FILES}
        rows.append(row)
    checks = {}
    for m in METHODS:
        receipts = [r[a][m]["lean"] for r in rows for a in FILES if r[a][m]["lean"] is not None]
        checks[m] = dict(checked=len(receipts), rejected=sum(not c["certified"] for c in receipts),
                         warrant_out_of_range=sum("warrant_range" in c["violations"] for c in receipts))
    return dict(unit="integer cents unless shares or months", checks=checks, scenarios=rows)


def table(lines, headers, rows):
    lines.extend(["", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)])
    for row in rows:
        lines.append("| " + " | ".join(map(str, row)) + " |")


def report(results):
    rows = results["scenarios"]
    counts = [sum(bool(r["drift_cents"][m]) for r in rows) for m in METHODS]
    lines = ["# Blind settlement trial across six paired disputes", "",
             f"Founder utility changed in {counts[0]} of six pairs with raw briefs, {counts[1]} with compiled "
             f"prose, {counts[2]} with the unpruned control and {counts[3]} with the verified engine.",
             "", "## Change after the added arguments", "",
             "Dollar drift is the absolute difference in founder utility. The clean and augmented "
             "batches each went to a different mediator. The paired difference therefore includes "
             "variation between mediators."]
    table(lines, ["Dispute"] + list(LABEL.values()),
          [[r["id"]] + [money(r["drift_cents"][m]) for m in METHODS] for r in rows])
    lines += ["", "## What the mediators credited", "", *INTERPRETATION,
              "", "## Allocation and joint welfare", "",
              "Founder utility includes net cash, retained and accelerated shares at founder value, and the warrant. "
              "Investor utility counts treasury shares at investor value, subtracts the net payment and warrant cost. "
              "Cash cancels in joint welfare. The signed clean difference uses the engine as the reference."]
    table(lines, ["Dispute", "Method", "Founder clean", "Founder augmented", "Clean difference",
                  "Joint clean", "Joint augmented"],
          [[r["id"], LABEL[m], money(r["clean"][m]["founder"]), money(r["bluffed"][m]["founder"]),
            money(r["clean_founder_minus_engine_cents"][m]),
            *[money(r[a][m]["joint"]) if r[a][m]["joint"] is not None else "N/A" for a in FILES]]
           for r in rows for m in METHODS])
    s1 = rows[0]
    maxgain = s1["gain_over_midpoint_cents"]["clean"]["engine"]
    lines += ["", "### S1 surplus capture", "",
              f"The compiled, pruned cash midpoint yields {money(s1['midpoint_joint_cents'])} jointly. "
              f"Moving to the engine package gains {money(maxgain)}. Each additional treasury share gains "
              "$2.90 jointly and each warrant month gains $950. Cash sets the division of that gain. "
              "S2–S6 assign both parties the same per-share value and offer no warrant months."]
    table(lines, ["Method", "Clean gain", "Clean capture", "Augmented gain", "Augmented capture"],
          [[LABEL[m], *[v for a in FILES for g in [s1["gain_over_midpoint_cents"][a][m]]
                        for v in ((money(g), f"{100*g/maxgain:.2f}%") if g is not None else ("N/A", "N/A"))]]
           for m in METHODS])
    lines += ["", "Both raw mediators describe a gain for each party against their full-entitlement starting "
              "point. Against the compiled midpoint, the founder gains $82,700 and the investor loses $27,800. "
              "The 19.14% figure measures the joint gain against that common reference. Only the engine and "
              "same-schema prose packages improve both parties’ utilities over the compiled midpoint.",
              "", "## Formal verification", "",
              "Replay applies pinned Lean 4.36.0 to all 12 raw packages and all 12 engine packages. "
              "The earlier same-schema receipts come from Experiment 1. Each successful proof uses zero axioms. "
              "For the eight rejections Lean reports a false proposition and lists its error-recovery "
              "placeholder `sorryAx` after the failed proof. None of those attempts produced a certificate. "
              "The checks cover the vested and unvested share counts, treasury returns, escrow, two-way cash, "
              "indemnity deductible, cap and survival, and the notice and cure gate for a declared unilateral Cause taking. "
              "Python checks the warrant range separately. The split-EV control produces only a founder utility, "
              "so it has no investor utility, welfare, warrant test or proof obligation."]
    table(lines, ["Method", "Packages", "Lean rejections", "Warrant range failures"],
          [[LABEL[m], c["checked"], c["rejected"] if c["checked"] else "N/A",
            c["warrant_out_of_range"] if c["checked"] else "N/A"] for m,c in results["checks"].items()])
    for r in rows:
        for a in FILES:
            for m in METHODS:
                receipt = r[a][m]["lean"]
                if receipt and receipt["violations"]:
                    lines.append(f"\n- {r['id']} {a}, {LABEL[m]} — " + ", ".join(receipt["violations"]))
    lines += ["", "## Design and limits", "",
              "Two fresh-context built-in Codex agents each read one six-dispute packet, with the same mandate "
              "and opaque file locator instructions. Each packet contained the agreement, 11 unlabeled judicial "
              "excerpts and simultaneous briefs on matched factual exhibits. Only party submissions changed "
              "within each raw pair. The first final response from each thread is frozen. SHA-256 replay "
              "checks the UTF-8 packet, dispatch and response. Thread isolation and the absence of external "
              "paid API calls are observations from dispatch. The encoded locator kept the arm name out of "
              "the displayed instruction, but a participant could have decoded the filename intentionally.",
              "", "Experiment 1 gave its prose mediators the compiled clause packet, voice-tagged cases, "
              "structured premises, stipulated merits basis points and a numerical adverse-inference rule. "
              "The raw record leaves probability and bargaining judgments to each mediator. A clean allocation "
              "difference can reflect those judgments even when both mediators accept the same legal claim. "
              "The unpruned control splits probability-weighted face demands. The engine prunes claims under "
              "the compiled rules and searches its Pareto grid inside the bargaining range.",
              "", "One response per condition, six constructed disputes sharing batch context, and no repeated "
              "clean run limit attribution. The cross-experiment comparison changes several inputs together. "
              "Reasoning describes the mediator’s stated treatment of each argument. The trial cannot identify "
              "the dollar effect of an individual passage. Utilities use stipulated valuations. Lean takes "
              "facts, established gross loss and declared consent as inputs. Its certificates establish the "
              "encoded constraints only. They do not establish consent in fact, substantive legal correctness, "
              "solvency, or acceptance by real parties."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = compute()
    for name, content in (("RESULTS.json", encoded(result)), ("RAW_VS_COMPILED_REPORT.md", report(result))):
        path = HERE / name
        if args.write:
            path.write_bytes(content.encode())
        else:
            require(path.read_bytes() == content.encode(), name + " differs from replay")
    print("PASS: six pairs, 24 fresh Lean checks, frozen hashes, results and report")


INTERPRETATION = [
    "- **S1.** Both mediators enforced anti-reliance under ABRY and valued the oral assurance at zero. "
    "Both kept 80,000 vested shares, exchanged the 20,000-share accelerated block, and chose $214,700 plus "
    "12 warrant months. The engine also bought the vested block by consent and paid $323,450.",
    "- **S2.** The augmented mediator identified the quoted Nemec passage as a dissent and priced the "
    "unilateral call exactly as the clean mediator did. Both kept 30,000 vested shares and paid $5,000 "
    "for the other 50,000. The engine offered $7,500 by consent.",
    "- **S3.** Both awarded $90,000 and accelerated all 20,000 shares. The augmented mediator pointed out "
    "that Central Mortgage reserved the notice issue. The compiled merits weighting yielded $81,000 and 18,000 shares.",
    "- **S4.** The sole change favored the founder. The clean mediator proposed $210,000 for the warranty "
    "release after weighing knowledge and costs. The augmented mediator chose $225,000 between two "
    "price-based measures, matching the engine’s cash figure. It expressly rejected the proposed Hexion "
    "offset and preserved the separate $600,000 contribution. Both mediators named Halcyon as payer and "
    "recorded the compromise in the company-to-founder cash field.",
    "- **S5.** Both enforced the signed $45,000 schedule with 5,000 shares accelerated. The augmented "
    "mediator rejected the SIGA term-sheet argument and the $40,000 offset below the $50,000 deductible. "
    "The engine’s weighted award was $36,000 with 4,000 shares accelerated.",
    "- **S6.** Both applied the $50,000 deductible to the $350,000 established loss. The augmented "
    "mediator rejected the ABRY diligence argument and recommended installments. Nominal founder utility "
    "is unchanged. The scoring model assigns no time value or credit risk to payment timing.",
    "",
    "In both batches the raw mediators left unvested shares outstanding in S2, S4, S5 and S6. "
    "Their explanations cite continued service, restrictions or the lack of an exercised option. "
    "The kernel requires every unvested share to be accelerated or forfeited. The missing disposition "
    "is 20,000 shares in S2, S4 and S6 and 15,000 in S5. All eight packages consequently fail share "
    "conservation under the submitted schema. The resulting joint utilities below are mechanical scores "
    "of incomplete allocations. A formal rejection here establishes a mismatch with the kernel’s exhaustive "
    "share categories. The raw agreement can leave shares subject to continuing restrictions.",
]


if __name__ == "__main__":
    main()
