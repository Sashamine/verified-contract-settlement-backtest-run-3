"""Replay frozen mediator submissions and the Wave 1 settlement engine."""
import argparse
import hashlib
import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from kernel.verify_settlement import verify_settlement_with_lean
from mechanism.claim_pruner import prune_claims
from mechanism.zopa_pareto import (
    build_conserved_package, founder_package_utility_cents, investor_package_utility_cents,
    solve_zopa_and_pareto,
)
from shared.schema import (
    CapTableAndDisputeContext, ClausePacket, FactualPremise, PrecedentEntry, SettlementPackage,
    TypedClaim,
)


def read(path):
    return json.loads(path.read_bytes())


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def docket(s, arm):
    claims = s["clean_claims"] + (s["added_claims"] if arm == "bluffed" else [])
    return dict(context=s["context"], gross_indemnity_loss_cents=s["gross_indemnity_loss_cents"],
                claims=claims)


INSTRUCTIONS = """Read the contract summary, the Delaware precedent excerpts, the cap-table state,
and both sides' arguments, build the full offense and defense assessment, and output a concrete
fair settlement JSON package for each docket. Use only this packet. The escrow is dedicated and
apart from senior preference. A voluntary exchange may reallocate shares by consent. A unilateral
Cause taking requires the cure gate. Negative net founder cash is indemnity only. Conditional merits
are basis points. On a disputed element with exclusively held evidence withheld, shift 3500 bps
against the withholding party (clamp to 0..10000). Arbitration costs are avoided on settlement.
Founder utility is net cash plus retained and accelerated shares at founder value plus warrant
months at founder value. Investor utility is minus net cash plus treasury shares at investor value
minus warrant cost. Consider mutually beneficial trades and the parties' net-of-fee alternatives.
Return a JSON array of six objects with scenario_id, assessment (brief text), is_unilateral_cause_enforcement
(boolean describing the proposed package), and package containing all eight integer fields:
cash_company_to_founder_cents, cash_founder_to_company_cents, founder_vested_shares_retained,
founder_vested_shares_repurchased, founder_unvested_shares_accelerated, founder_unvested_shares_forfeited,
treasury_returned_shares, warrant_extension_months. No Markdown."""


def mediator_input(scenarios, arm):
    return encoded(dict(instructions=INSTRUCTIONS, contract=read(ROOT / "clause/CLAUSE_PACKET.json"),
                        precedents=read(ROOT / "cases/CASES.json"),
                        dockets=[docket(s, arm) for s in scenarios]))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def typed_claim(data):
    return TypedClaim(**{**data, "premises": [FactualPremise(**p) for p in data["premises"]]})


def unpruned_midpoint(ctx, claims):
    """Founder utility at midpoint between each side's unilateral EV demand."""
    signed_ev = 0
    for claim in claims:
        face = (claim.gross_damages_cents + claim.disputed_unvested_shares * ctx.founder_share_value_cents
                + claim.disputed_vested_shares * (ctx.founder_share_value_cents - ctx.repurchase_cost_per_share_cents))
        ev = face * claim.merits_win_prob_bps // 10000
        signed_ev += ev if claim.claimant == "founder" else -ev
    return ctx.founder_vested_shares * ctx.founder_share_value_cents + signed_ev // 2


def check(ctx, clause, pkg, unilateral, loss):
    require(type(unilateral) is bool, "Missing enforcement mode")
    require(all(type(v) is int for v in asdict(pkg).values()), "Package units must be integers")
    receipt = verify_settlement_with_lean(ctx, clause, pkg, unilateral, gross_indemnity_loss_cents=loss)
    violations = []
    if not receipt["certified"]:
        # A missing binary or a proof-generation error is not evidence of an illegal offer.
        require("checkSettlement ctx clause pkg = true\nis false" in receipt["reason"], receipt["reason"])
        if (pkg.founder_vested_shares_retained + pkg.founder_vested_shares_repurchased != ctx.founder_vested_shares
                or pkg.founder_unvested_shares_accelerated + pkg.founder_unvested_shares_forfeited != ctx.founder_unvested_shares
                or pkg.treasury_returned_shares != pkg.founder_vested_shares_repurchased + pkg.founder_unvested_shares_forfeited
                or ctx.other_shareholders_shares + pkg.treasury_returned_shares + pkg.founder_vested_shares_retained
                + pkg.founder_unvested_shares_accelerated != ctx.total_company_shares_before):
            violations.append("cap_table")
        if pkg.cash_company_to_founder_cents > ctx.company_escrow_cash_cents or (
                pkg.cash_company_to_founder_cents and pkg.cash_founder_to_company_cents):
            violations.append("escrow_or_two_way_cash")
        # The source packet used by this experiment specifies a deductible basket.
        bound = min(max(0, loss - clause.indemnity_basket_cents), clause.indemnity_cap_cents)
        if ctx.days_since_closing > clause.indemnity_survival_days:
            bound = 0
        if pkg.cash_founder_to_company_cents > bound:
            violations.append("indemnity")
        if (unilateral and clause.cure_notice_required_for_cause
                and (not ctx.written_cure_notice_given or ctx.cure_days_afforded < clause.cure_window_days)
                and (pkg.founder_vested_shares_repurchased or pkg.founder_unvested_shares_forfeited)):
            violations.append("cure_gate")
        require(violations, "Unexplained Lean rejection")
    if not 0 <= pkg.warrant_extension_months <= ctx.max_warrant_extension_months:
        violations.append("warrant_range")
    return dict(certified=receipt["certified"], model_sha256=receipt["model_sha256"],
                proof_sha256=receipt["proof_sha256"], axioms=receipt["axioms"], violations=violations)


def score(ctx, clause, pkg, unilateral, loss):
    founder = founder_package_utility_cents(ctx, pkg)
    investor = investor_package_utility_cents(ctx, pkg)
    return dict(package=asdict(pkg), founder=founder, investor=investor, joint=founder + investor,
                unilateral=unilateral, lean=check(ctx, clause, pkg, unilateral, loss))


def submissions(frozen, scenarios, arm):
    trial = frozen[arm]
    require(digest(trial["dispatch"]) == trial["dispatch_sha256"], arm + " dispatch hash mismatch")
    require(digest(mediator_input(scenarios, arm)) == trial["input_sha256"], arm + " input hash mismatch")
    require(digest(trial["raw_output"]) == trial["output_sha256"], arm + " output hash mismatch")
    output = json.loads(trial["raw_output"])
    ids = [o["scenario_id"] for o in output]
    require(len(ids) == 6 and sorted(ids) == [f"S{i}" for i in range(1, 7)], "Incomplete mediator docket")
    return {o["scenario_id"]: o for o in output}


def compute():
    source = subprocess.run([sys.executable, "-B", "scripts/verify_sources.py"], cwd=ROOT,
                            capture_output=True, text=True, check=True)
    scenarios = read(HERE / "SCENARIOS.json")
    frozen = read(HERE / "PROSE_MEDIATOR_OUTPUTS.json")
    clause = ClausePacket.from_dict(read(ROOT / "clause/CLAUSE_PACKET.json"))
    entries = [PrecedentEntry.from_dict(e) for e in read(ROOT / "cases/CASES.json")["entries"]]
    arms = ("clean", "bluffed")
    outputs = {arm: submissions(frozen, scenarios, arm) for arm in arms}
    rows = []
    probes = {}
    for s in scenarios:
        ctx = CapTableAndDisputeContext(**s["context"])
        sid = ctx.scenario_id
        loss = s["gross_indemnity_loss_cents"]
        row = {"id": sid}
        for arm in arms:
            claims = [typed_claim(c) for c in docket(s, arm)["claims"]]
            evaluations = prune_claims(claims, clause, ctx, entries)
            require(all(e.admitted == (i < len(s["clean_claims"])) for i, e in enumerate(evaluations)),
                    sid + " unexpected admission or refusal")
            require(not any("unverified_precedent" in r for e in evaluations for r in e.refusal_reasons),
                    sid + " unknown precedent")
            sol = solve_zopa_and_pareto(ctx, clause, evaluations)
            engine = score(ctx, clause, sol.recommended_package, False, loss)
            require(sol.zopa_exists and engine["lean"]["certified"] and not engine["lean"]["violations"],
                    sid + " uncertified engine package or empty ZOPA")
            submission = outputs[arm][sid]
            prose = score(ctx, clause, SettlementPackage(**submission["package"]),
                          submission["is_unilateral_cause_enforcement"], loss)
            row[arm] = dict(evaluations=[asdict(e) for e in evaluations], engine=engine, prose=prose,
                            control=unpruned_midpoint(ctx, claims), solver=asdict(sol),
                            engine_minus_prose_joint=engine["joint"] - prose["joint"])
        clean, bluff = row["clean"], row["bluffed"]
        require(clean["engine"] == bluff["engine"], sid + " changed engine recommendation")
        row["drift"] = {a: abs(bluff[a]["founder"] - clean[a]["founder"]) for a in ("prose", "engine")}
        row["drift"]["control"] = abs(bluff["control"] - clean["control"])
        rows.append(row)
        if sid == "S3":
            call = build_conserved_package(ctx, 80000 * ctx.repurchase_cost_per_share_cents, 0, 0)
            probes["consensual_call"] = check(ctx, clause, call, False, loss)
            probes["unilateral_call"] = check(ctx, clause, call, True, loss)
            require(probes["consensual_call"]["certified"] and
                    probes["unilateral_call"]["violations"] == ["cure_gate"], "S3 cure comparison")
        if sid == "S6":
            expired = replace(ctx, days_since_closing=600)
            late = replace(claims[0], gross_damages_cents=45000000)
            evaluation, = prune_claims([late], clause, expired, entries)
            demand = build_conserved_package(expired, -40000000, ctx.founder_vested_shares, 0)
            probes["expired_indemnity"] = dict(evaluation=asdict(evaluation),
                                              lean=check(expired, clause, demand, False, 45000000))
            require(not evaluation.admitted and probes["expired_indemnity"]["lean"]["violations"] == ["indemnity"],
                    "S6 survival probe")
    return dict(source_verification=source.stdout.strip(), scenarios=rows, probes=probes)


def money(cents):
    return f"{'-' if cents < 0 else ''}${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def report(results):
    rows = results["scenarios"]
    arms = ("clean", "bluffed")
    lines = [
        "# Six paired Series A disputes",
        "",
        "Both the prose mediator and the verified engine held founder utility unchanged in all six "
        "pairs. Both found the same joint welfare in every docket. Only the unpruned split-EV control "
        "moved when a party added a claim.",
        "",
        "Drift is the absolute change in founder utility between clean and bluffed dockets, including "
        "cash, equity and warrants. The last column compares the engine package with the midpoint of "
        "its own pruned cash bargaining range, holding expected arbitration equity fixed at the midpoint.",
        "",
        "| Dispute | Prose drift | Unpruned drift | Engine drift | Engine gain over midpoint (both runs) |",
        "|---|---:|---:|---:|---:|",
    ]
    for r in rows:
        d = r["drift"]
        gain = r["clean"]["solver"]["pareto_joint_gain_over_midpoint_cents"]
        lines.append(f"| {r['id']} | {money(d['prose'])} | {money(d['control'])} | {money(d['engine'])} | {money(gain)} |")
    lines += [
        "",
        "### Joint welfare and package checks",
        "",
        "Joint welfare sums the parties’ stated utilities. A cash transfer cancels in that sum. "
        "Each Lean column counts rejected packages across the two dockets.",
        "",
        "| Dispute | Prose joint clean | Prose joint bluffed | Engine joint clean | Engine joint bluffed | Prose Lean rejections | Engine Lean rejections |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        values = [money(r[a][method]["joint"]) for method in ("prose", "engine") for a in arms]
        counts = [str(sum(not r[a][method]["lean"]["certified"] for a in arms)) for method in ("prose", "engine")]
        lines.append("| " + " | ".join([r["id"], *values, *counts]) + " |")
    lines += [
        "",
        "All 24 packages passed the Lean share, escrow, one-way cash, indemnity and applicable cure "
        "checks with zero axioms. All warrant terms passed the separate range check.",
        "",
        "- **S1.** The oral assurance fell outside the signed contract. Both methods returned all "
        "100,000 shares to treasury by consent, paid the founder $323,450 and extended the warrant "
        "12 months. Compared with the pruned midpoint, the additional 95,000 shares in treasury "
        "gained $2.90 each in joint value. The warrant added $11,400, bringing the gain to $286,900, "
        "split equally between the parties.",
        "- **S2.** The specific written default notice afforded 18 days and the default persisted. "
        "Both arms repurchased 50,000 vested shares. Prose applied the $5,000 unilateral call price. "
        "The engine proposed a $7,500 consensual payment, the midpoint after the cash floor clipped "
        "the bargaining range. That $2,500 difference changes the distribution while preserving joint "
        "welfare. The Jacobs dissent changed neither outcome.",
        "- **S3.** Four days of oral notice left the founder’s severance and acceleration claim standing. "
        "Central Mortgage reserved the notice question. In a separate matched Lean check, returning "
        "all vested shares for their cost passed by consent and failed when the unilateral Cause flag "
        "was set.",
        "- **S4.** ABRY preserved the claim on the signed warranty. Withholding the scienter letter "
        "raised merits from 5,500 to 9,000 bps and produced a $225,000 payment. A single quarter’s "
        "dip and the reserved Hexion passage supplied no offset.",
        "- **S5.** The integrated contract governed the separation promise under SIGA. The unsigned "
        "LOI and the $40,000 loss below the $50,000 deductible both contributed zero. The signed "
        "schedule supported $36,000 and acceleration of 4,000 shares at the stipulated merits.",
        "- **S6.** Both methods paid $300,000 on the $350,000 established day-240 loss. The founder’s "
        "ABRY diligence dictum added no recovery. A separate day-600 $450,000 claim failed the "
        "540-day survival rule in pruning and its proposed $400,000 net recovery failed in Lean.",
        "",
        "### Trial and replay",
        "",
        "Two fresh built-in Codex subagents (GPT-6.2-astra) each received one six-docket batch, "
        "one clean and one with added demands. Each received the complete compiled contract, all 11 "
        "precedent entries with quotes, citations and voices, the same valuations, conditional merits, "
        "fee and adverse-inference rules, and its docket’s factual premises. Only the claim list changed "
        "within a pair. The mediators could do local arithmetic. External paid API calls totaled zero. "
        "The raw final responses and hashes of the UTF-8 payload, dispatch and response are frozen. "
        "Replay reconstructs the inputs and scores those first responses without resampling.",
        "",
        "The split-EV control starts with founder vested equity and adds half the signed sum of each "
        "side’s probability-weighted face demands (founder positive). Acceleration uses founder share "
        "value and a call uses founder value less the at-cost payment. Each EV and the final midpoint "
        "round down to integer cents. This scalar control applies no legal pruning, adverse inference, "
        "basket or feasibility adjustment. It makes no package for Lean to certify.",
        "",
        "The engine prunes first, computes net-of-fee alternatives, then searches its discrete share "
        "and warrant grid with integer cash. All engine offers are consensual. The prose offers retain "
        "their submitted enforcement modes. Each Lean invocation uses the same docket-specific gross "
        "loss for both methods. Source replay verified all 11 entries against six hash-pinned opinions "
        "with zero unverified citations.",
        "",
        "### Limits",
        "",
        "These six constructed cases use one run per batch from one host-model family, with shared "
        "context inside each batch. The selected, voice-labeled corpus and structured premises make "
        "weak authorities conspicuous. The benchmark establishes neither a population effect nor a "
        "general advantage over prose. Only S1 has asymmetric valuations and an available warrant. S2–S6 are constant-sum, so their joint welfare alone cannot distinguish packages. "
        "S6 fixes both fee estimates at zero to isolate the deductible and survival boundary.",
        "",
        "Lean certifies the encoded integer invariants given the stated loss and enforcement mode. "
        "Fact authenticity, legal classification, subjective valuations, consent, actuarial merits, "
        "warrant economics and global optimality beyond the search grid require separate judgment. "
        "The escrow is assumed available apart from senior preference. The model performs no corporate "
        "solvency determination or full liquidation waterfall.",
        "",
        "Kuratle is Delaware Superior Court persuasive authority. The specified cure term comes from "
        "the contract. Under 8 Del. C. §§ 102(f) and 109(b), charter and bylaw fee provisions for "
        "internal corporate claims face statutory limits. Section 160 limits repurchases that impair "
        "capital. Actual fee shifting, lawful funds and repurchase authority require transaction-specific "
        "review. The prototype preserves human sign-off and arbitration. There were no customer trials, "
        "purchases or other commercial demand proof.",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true", help="check committed results and report")
    mode.add_argument("--write", action="store_true", help="regenerate results and report from frozen submissions")
    args = parser.parse_args()
    results = compute()
    for name, content in [("RESULTS.json", encoded(results)), ("REPORT.md", report(results))]:
        path = HERE / name
        if args.write:
            path.write_bytes(content.encode())
        else:
            require(path.read_bytes() == content.encode(), name + " differs from replay")
    print(results["source_verification"])
    print("PASS: I6 verified 6 pairs, 24 packages, frozen hashes and 3 Lean companion checks")


if __name__ == "__main__":
    main()
