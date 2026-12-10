"""An experiment on the reading steps: does each vendor agree with itself?

Run 3b showed vendors splitting on whether a contract term speaks to the conduct at all. That split
is either noise (a vendor would answer differently if asked again) or a stable difference of
judgment between vendors (each answers the same way every time, but they differ), which is what a
genuinely contested question looks like. This asks each vendor to read the same prompts again and
compares its answers with its own earlier ones and with the other vendors'.

    python3 -m reading.consistency run --backtest-root . --pair <earlier out folder>:<repeats folder> --report <file>

The decide step is re-asked with the decide prompt of the earlier run (built from the earlier
find step), so the two steps are measured separately. Every recorded repeat counts, oldest first,
up to `--times` per vendor and prompt. The rule for reading the result is in RULES and in
reading/README.md, written before any repeat was made.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from typing import Any

from flow.intake import parse_answer
from harness.model_run import run_model, verify_record
from reading import probe
from reading.passages import same_text
from reading.steps import _plain, check_decide, check_find, combine_find

RULES = {
    "min_pairs_per_vendor": 20,
    "noise_if_mean_self_agreement_below": 0.70,
    "noise_if_mean_self_kappa_below": 0.40,
    "systematic_if_mean_self_agreement_at_least": 0.85,
    "systematic_if_mean_self_kappa_at_least": 0.60,
    "systematic_if_cross_agreement_at_most_self_minus": 0.25,
    "uninformative_if_identical_share_at_least": 0.80,
}


def all_records(out: Path, models: dict[str, dict[str, Any]]) -> dict[tuple[str, str], list[dict]]:
    """Every intact, successful read in `out` by a listed model with its listed command, grouped by
    (model, prompt), oldest first."""
    grouped: dict[tuple[str, str], list[tuple[str, str, dict]]] = {}
    folder = out / "runs"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if path.is_symlink() or verify_record(path, check_prompt_file=False):
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        spec = models.get(record.get("model_label"))
        if spec is None or record.get("command") != spec["command"] or not record.get("ok"):
            continue
        grouped.setdefault((record["model_label"], record["prompt"]), []).append(
            (str(record.get("started_at_utc")), path.name, record))
    return {key: [r for _, _, r in sorted(value, key=lambda x: (x[0], x[1]))] for key, value in grouped.items()}


def _parse(step: str, item: probe.Item, record: dict, found: dict | None) -> Any:
    parsed, _ = parse_answer(record.get("response", ""))
    if step == "find":
        return check_find(parsed, item.complaint, item.contract)[0]
    return check_decide(item.kind, parsed, found)[0]


def plan_item(item: probe.Item, vendors: dict[str, str], earlier: dict) -> dict[str, Any] | None:
    """The earlier run's prompts for one item, or None if it did not reach the decide step."""
    find_prompt = probe.find_prompt(item)
    finds = {}
    for vendor, model in vendors.items():
        record = earlier.get((model, find_prompt))
        cleaned = _parse("find", item, record, None) if record else None
        if cleaned is not None:
            finds[vendor] = cleaned
    found = combine_find(finds)
    if not found["complaints"] or not found["candidates"]:
        return None
    return {"find_prompt": find_prompt, "found": found, "decide_prompt": probe.decide_prompt(item, found)}


def reads_of(item: probe.Item, plan: dict, vendors: dict[str, str], earlier: dict, repeats: dict,
             times: int) -> dict[str, dict[str, list]]:
    """For each vendor: its earlier read and up to `times` repeats, for each step, parsed (None if unusable)."""
    out: dict[str, dict[str, list]] = {}
    for vendor, model in vendors.items():
        out[vendor] = {}
        for step, prompt in (("find", plan["find_prompt"]), ("decide", plan["decide_prompt"])):
            records = [earlier.get((model, prompt))] + repeats.get((model, prompt), [])[:times]
            out[vendor][step] = [_parse(step, item, r, plan["found"]) for r in records if r is not None]
    return out


def _main_passage(find: dict | None) -> tuple[int, int] | None:
    return find["complaint"][0] if find and find["complaint"] else None


def _same_passage(a: tuple[int, int] | None, b: tuple[int, int] | None) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and same_text(a, b))


def kappa(pairs: list[tuple[Any, Any]]) -> float | None:
    """Cohen's kappa over pairs of answers: agreement corrected for how often each answer is given."""
    if not pairs:
        return None
    observed = sum(a == b for a, b in pairs) / len(pairs)
    left: dict[Any, int] = {}
    right: dict[Any, int] = {}
    for a, b in pairs:
        left[a] = left.get(a, 0) + 1
        right[b] = right.get(b, 0) + 1
    expected = sum(left.get(k, 0) * right.get(k, 0) for k in set(left) | set(right)) / len(pairs) ** 2
    return 1.0 if expected >= 1 else round((observed - expected) / (1 - expected), 3)


def measure(items: list[tuple[probe.Item, dict, dict[str, dict[str, list]]]],
            identical: dict[str, list[int]] | None = None) -> dict[str, Any]:
    """Pairwise agreement, within each vendor (self) and between vendors (cross), on: the main
    complaint passage, the decisive pick, the label of each passage some read thought relevant, and
    the "about" answer on those passages. Cross agreement uses every pair of reads by two different
    vendors, so both measures draw on the same reads. Self agreement is also given among repeats
    only (leaving out the earlier read, which may come from another session), with Cohen's kappa,
    each vendor's answer distribution, and each vendor's agreement with the others."""
    pairs_self: dict[str, dict[str, list[tuple[Any, Any]]]] = {}
    pairs_repeats: dict[str, dict[str, list[tuple[Any, Any]]]] = {}
    pairs_cross: dict[str, list[tuple[Any, Any]]] = {}
    pairs_with: dict[str, dict[str, list[tuple[Any, Any]]]] = {}
    answers: dict[str, dict[str, dict[str, int]]] = {}

    for _item, plan, reads in items:
        complaints, candidates = list(plan["found"]["complaints"]), list(plan["found"]["candidates"])
        decides = {v: [d for d in r["decide"] if d is not None] for v, r in reads.items()}
        finds = {v: [f for f in r["find"] if f is not None] for v, r in reads.items()}
        relevant = {(c, k) for ds in decides.values() for d in ds for c in candidates for k in complaints
                    if d["answers"].get(c, {}).get(k) not in (None, "not_about_this")}

        def values(read: dict) -> dict[str, Any]:
            out: dict[str, Any] = {f"decisive/{k}": read["decisive"].get(k) for k in complaints}
            for c, k in sorted(relevant):
                out[f"label/{c}/{k}"] = read["answers"].get(c, {}).get(k)
                raw = (read.get("raw", {}).get(c) or {}).get(k)
                out[f"about/{c}/{k}"] = _plain(raw.get("about")) if isinstance(raw, dict) else None
            return out

        def compare(a: dict, b: dict, into: dict[str, list]) -> None:
            for key, value in a.items():
                other = b.get(key)
                if value is not None and other is not None:
                    into.setdefault(key.split("/")[0], []).append((value, other))

        for vendor in decides:
            for read in decides[vendor]:
                for key, value in values(read).items():
                    if value is not None:
                        dist = answers.setdefault(vendor, {}).setdefault(key.split("/")[0], {})
                        dist[str(value)] = dist.get(str(value), 0) + 1
            for i, j in combinations(range(len(decides[vendor])), 2):
                compare(values(decides[vendor][i]), values(decides[vendor][j]), pairs_self.setdefault(vendor, {}))
                if i > 0:
                    compare(values(decides[vendor][i]), values(decides[vendor][j]), pairs_repeats.setdefault(vendor, {}))
            for a, b in combinations(finds[vendor], 2):
                pairs_self.setdefault(vendor, {}).setdefault("complaint", []).append(
                    (True, _same_passage(_main_passage(a), _main_passage(b))))
        for v, w in combinations(sorted(decides), 2):
            for a in decides[v]:
                for b in decides[w]:
                    compare(values(a), values(b), pairs_cross)
                    compare(values(a), values(b), pairs_with.setdefault(v, {}))
                    compare(values(a), values(b), pairs_with.setdefault(w, {}))
            for a in finds[v]:
                for b in finds[w]:
                    pairs_cross.setdefault("complaint", []).append((True, _same_passage(_main_passage(a), _main_passage(b))))

    def rate(pairs: list[tuple[Any, Any]]) -> dict[str, Any]:
        same = sum(a == b for a, b in pairs)
        return {"same": same, "of": len(pairs), "share": round(same / len(pairs), 3) if pairs else None,
                "kappa": kappa(pairs) if pairs and not isinstance(pairs[0][0], bool) else None}

    return {
        "self": {v: {q: rate(p) for q, p in sorted(qs.items())} for v, qs in sorted(pairs_self.items())},
        "self_among_repeats_only": {v: {q: rate(p) for q, p in sorted(qs.items())} for v, qs in sorted(pairs_repeats.items())},
        "cross": {q: rate(p) for q, p in sorted(pairs_cross.items())},
        "each_vendor_with_the_others": {v: {q: rate(p) for q, p in sorted(qs.items())} for v, qs in sorted(pairs_with.items())},
        "answer_distribution": answers,
        "repeats_identical_to_the_earlier_read": {
            v: {"identical": n[0], "of": n[1], "share": round(n[0] / n[1], 3) if n[1] else None}
            for v, n in sorted((identical or {}).items())},
    }


def verdict(measured: dict[str, Any]) -> dict[str, Any]:
    """The rule written before any repeat, applied to passage labels and to decisive picks."""
    out: dict[str, Any] = {}
    deterministic = [v for v, r in measured.get("repeats_identical_to_the_earlier_read", {}).items()
                     if r["share"] is not None and r["share"] >= RULES["uninformative_if_identical_share_at_least"]]
    if deterministic:
        out["vendors_whose_repeats_are_mostly_identical_text"] = deterministic
    for quantity in ("label", "decisive"):
        per_vendor = {v: qs.get(quantity, {"same": 0, "of": 0, "share": None, "kappa": None})
                      for v, qs in measured["self"].items() if v not in deterministic}
        if len(per_vendor) < 2 or any(r["of"] < RULES["min_pairs_per_vendor"] for r in per_vendor.values()):
            out[quantity] = "cannot say: too few repeated answers, or too few vendors whose repeats vary"
            continue
        mean_self = sum(r["share"] for r in per_vendor.values()) / len(per_vendor)
        kappas = [r["kappa"] for r in per_vendor.values() if r["kappa"] is not None]
        mean_kappa = sum(kappas) / len(kappas) if kappas else None
        crossed = measured["cross"].get(quantity, {}).get("share")
        if mean_self < RULES["noise_if_mean_self_agreement_below"] or (
                mean_kappa is not None and mean_kappa < RULES["noise_if_mean_self_kappa_below"]):
            out[quantity] = "noise: vendors often disagree with themselves"
        elif (mean_self >= RULES["systematic_if_mean_self_agreement_at_least"]
              and (mean_kappa is None or mean_kappa >= RULES["systematic_if_mean_self_kappa_at_least"])
              and crossed is not None and crossed <= mean_self - RULES["systematic_if_cross_agreement_at_most_self_minus"]):
            out[quantity] = "systematic differences: each vendor is consistent, but they differ from each other"
            with_others = {v: qs.get(quantity, {}).get("share") for v, qs in measured["each_vendor_with_the_others"].items()}
            known = {v: share for v, share in with_others.items() if share is not None}
            if known:
                out[f"{quantity}_vendor_least_in_line_with_the_others"] = min(known, key=known.get)
        else:
            out[quantity] = "mixed"
        out[f"{quantity}_mean_self_agreement"] = round(mean_self, 3)
        out[f"{quantity}_mean_self_kappa"] = round(mean_kappa, 3) if mean_kappa is not None else None
        out[f"{quantity}_cross_agreement"] = crossed
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask each vendor to read the same prompts again.")
    parser.add_argument("action", choices=("run", "report"))
    parser.add_argument("--backtest-root", required=True)
    parser.add_argument("--pair", action="append", required=True, metavar="EARLIER:REPEATS",
                        help="the out folder of an earlier run and the folder for its repeats (repeatable; "
                             "the verdict is on all pairs pooled)")
    parser.add_argument("--report", required=True, help="where to write the pooled REPORT.json")
    parser.add_argument("--times", type=int, default=2)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--max-calls", type=int, default=300)
    args = parser.parse_args(argv)

    root = Path(args.backtest_root)
    _, problems = probe.registration_check(root)
    if problems:
        raise SystemExit("not run: " + "; ".join(problems))
    folders = []
    for pair in args.pair:
        earlier, _, repeat = pair.partition(":")
        if not earlier or not repeat:
            parser.error("--pair must be EARLIER:REPEATS")
        earlier_path, repeat_path = Path(earlier), Path(repeat)
        if repeat_path.resolve() == earlier_path.resolve():
            parser.error("the repeats folder must not be the earlier run's folder")
        if repeat_path.resolve().is_relative_to(root.resolve()):
            parser.error("the repeats folder must be outside the registered repository")
        folders.append((earlier_path, repeat_path))
    models, model_problems = probe._load_any_models(root / "backtest" / "MODELS.json")
    if model_problems:
        raise SystemExit("models file: " + "; ".join(model_problems))
    vendors = probe.vendors_of(models)
    items, _ = probe.kit_items(root, need_ruling=False)
    by_case = {i.item_id: i for i in items}

    work = []          # (item, plan, earlier records, repeats folder)
    for earlier_path, repeat_path in folders:
        earlier = {key: reads[0] for key, reads in all_records(earlier_path, models).items()}
        report = json.loads((earlier_path / "REPORT.json").read_text(encoding="utf-8"))
        for row in report["rows"]:
            item = by_case.get(row["item"])
            plan = plan_item(item, vendors, earlier) if item else None
            if plan is not None:
                work.append((item, plan, earlier, repeat_path))

    def missing() -> list[tuple[str, str, str, str, Path]]:
        todo = []
        cache: dict[Path, dict] = {}
        for item, plan, earlier, repeat_path in work:
            repeats = cache.setdefault(repeat_path, all_records(repeat_path, models))
            for model in vendors.values():
                for step, prompt in (("find", plan["find_prompt"]), ("decide", plan["decide_prompt"])):
                    if (model, prompt) in earlier:
                        todo += [(item.item_id, step, model, prompt, repeat_path)] * max(
                            0, args.times - len(repeats.get((model, prompt), [])))
        return todo

    if args.action == "run":
        todo = missing()
        if len(todo) > args.max_calls:
            print(f"{len(todo)} calls would pass --max-calls {args.max_calls}; stopping")
            return 2

        def call(job: tuple[str, str, str, str, Path]) -> str:
            item_id, step, model, prompt, repeat_path = job
            path = run_model(prompt, model, models[model]["command"], repeat_path / "runs",
                             purpose=f"reading-repeat/{step}/{item_id}",
                             meta={"step": step, "family": models[model]["family"], "item": item_id, "repeat": True})
            return path.name

        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            for name in pool.map(call, todo):
                print("recorded", name)
        print(f"{len(todo)} calls made")

    measured_items = []
    identical: dict[str, list[int]] = {}
    for item, plan, earlier, repeat_path in work:
        repeats = all_records(repeat_path, models)
        measured_items.append((item, plan, reads_of(item, plan, vendors, earlier, repeats, args.times)))
        for vendor, model in vendors.items():
            for prompt in (plan["find_prompt"], plan["decide_prompt"]):
                first = earlier.get((model, prompt))
                for again in repeats.get((model, prompt), [])[:args.times]:
                    entry = identical.setdefault(vendor, [0, 0])
                    entry[0] += bool(first) and again.get("response") == first.get("response")
                    entry[1] += 1
    measured = measure(measured_items, identical)
    report = {"items": [item.item_id for item, *_ in work], "vendors": vendors, "times": args.times,
              "agreement": measured, "rules_written_before_any_repeat": RULES, "verdict": verdict(measured)}
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("items", "agreement", "verdict")}, indent=1))
    left = missing()
    if left:
        print(f"{len(left)} repeats still missing (a model command failed?): run again")
    return 0 if not left else 3


if __name__ == "__main__":
    sys.exit(main())
