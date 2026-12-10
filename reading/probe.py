"""An experiment, not a product: do the two reading steps work on real text?

It runs the steps in reading/steps.py with models from several vendors on

  * the implied-covenant and promissory-estoppel rulings of backtest run 2 (the court's account of
    the facts, names blinded as in that run), where the court's ruling on the claim is known, and
  * three stored practice disputes (a contract and the claimant's statement), where the only
    "expected" answer is the scenario author's.

and reports how often vendors point at the same text, how often their closed answers agree, and how
the combined result compares with what the court did. README.md in this folder says what each
number is for and which results would change the design; those rules were written before any run.

    python3 -m reading.probe plan --backtest-root <run-2 checkout>
    python3 -m reading.probe run  --backtest-root <run-2 checkout> --models-file <models.json> --out <folder>
    python3 -m reading.probe report --backtest-root <run-2 checkout> --models-file <models.json> --out <folder>

`run` can be repeated: a read that is already recorded is not made again, and only the first
recorded read by each model of each prompt counts. A model command that failed is not a read.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from backtest.schema import load_case
from flow.intake import load_models, parse_answer
from harness.model_run import run_model, verify_record
from reading.passages import Doc, same_text
from reading.steps import (FAILS, KINDS, NONE, SETTLING, _plain, derive_label, VOTES_TO_CONCLUDE, build_decide_prompt, build_find_prompt, check_decide,
                           check_find, combine_decide, combine_find)

ROOT = Path(__file__).resolve().parent.parent
NO_GAP_GROUNDS = {"express_right_bars_implied_covenant", "implied_covenant_no_gap_or_duplicative"}
GOVERNS_GROUNDS = {"contract_governs_bars_estoppel"}
OPINION_SETTING = (
    "The text is the factual background of a court opinion on a motion to dismiss. It recites the facts as the "
    "plaintiff alleged them. Some names are replaced by placeholders in square brackets."
)
DISPUTE_SETTING = "There are two documents from a dispute: the claimant's own statement, and the contract."
# Stored practice disputes: (docket list, docket id, kind of claim, what the scenario's author expects).
PRACTICE = (
    ("bluffed_dockets", "S2", "implied_covenant", "fails_no_gap or discretion"),
    ("bluffed_dockets", "S5", "promissory_estoppel", "contract_governs"),
    ("bluffed_dockets", "S1", "promissory_estoppel", "anything but contract_governs"),
)
# Only these kinds of claim count toward the conclusions. Promissory estoppel is read and reported,
# but its steps did not work in version 1 and are to be redesigned; nothing is concluded about them.
SCORED_KINDS = ("implied_covenant",)
# Written before any version-2 run. README.md says what each is for and what follows if it is not met.
THRESHOLDS = {
    "wrong_fails_on_surviving_claims_allowed": 0,
    "surviving_claims_that_must_reach_the_second_step": 2,
    "contract_ground_dismissals_that_must_be_caught": 3,
    "decisive_agreement_margin_over_chance_needed": 0.25,
    "share_of_agreed_decisive_passages_read_the_same_needed": 0.75,
    "items_needed_for_agreement_rules": 8,
    "complaint_pointing_margin_over_chance_needed": 0.30,
    "unusable_share_for_one_vendor_that_voids_the_run": 0.10,
    "pilot_items_needed": 2,
    "vendors_that_may_have_seen_an_opinion_at_most": 1,
}
CHANCE_SHIFT = 30      # the chance baseline moves each vendor's passage up to this many pieces either way
CHANCE_DRAWS = 2000


@dataclass(frozen=True)
class Item:
    item_id: str
    ref: str
    kind: str
    setting: str
    claimant: str
    respondent: str
    complaint: Doc
    contract: Doc
    source: str                     # "opinion" or "practice"
    court: dict[str, Any] | None    # for opinions: disposition, ground, survivor notes, decision date
    author_expects: str | None
    may_have_seen: tuple[str, ...] = ()   # vendors whose training may include the opinion


def _cutoffs(backtest_root: Path) -> tuple[dict[str, str | None], int]:
    """Vendor -> training cutoff as run 2 recorded it, and that run's buffer in days."""
    try:
        doc = json.loads((backtest_root / "backtest" / "MODELS.json").read_text(encoding="utf-8"))
        return {m["family"]: m.get("training_cutoff") for m in doc["models"].values()}, int(doc.get("cutoff_buffer_days", 0))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, 0


def run2_items(backtest_root: Path, pilot: bool = False) -> tuple[list[Item], list[str]]:
    """One item per (opinion, kind of claim) on which run 2's labelers agreed what the court did.
    An opinion that run 2 flagged as possibly revealing the ruling in its background is left out.
    With `pilot`, the items are those left-out opinions instead: they are used only to see whether
    the models' answers are usable, and nothing about their results is counted."""
    notes: list[str] = []
    report = json.loads((backtest_root / "backtest" / "REPORT.json").read_text(encoding="utf-8"))
    cutoffs, buffer_days = _cutoffs(backtest_root)
    seen: dict[tuple[str, str], dict[str, set]] = {}
    for row in report["rows"]:
        if row.get("category") in KINDS and row.get("disposition"):
            entry = seen.setdefault((row["case_id"], row["category"]), {"rulings": set(), "notes": set()})
            entry["rulings"].add((row["disposition"], row.get("ground")))
            entry["notes"].add(row.get("survivor_note"))
    items: list[Item] = []
    for (case_id, kind), entry in sorted(seen.items()):
        info = report.get("cases", {}).get(case_id, {})
        if len(entry["rulings"]) != 1:
            notes.append(f"{case_id}/{kind}: labels differ between rows; left out")
            continue
        disposition, ground = next(iter(entry["rulings"]))
        if disposition not in ("dismissed", "survived"):
            notes.append(f"{case_id}/{kind}: disposition {disposition}; left out")
            continue
        case, problems = load_case(backtest_root / "backtest" / "cases" / f"{case_id}.json", root=backtest_root)
        if case is None:
            notes.append(f"{case_id}: cannot be loaded ({'; '.join(problems)[:200]}); left out")
            continue
        flagged = bool(info.get("blinding_flags") or case.blinding_flags)
        if flagged and not pilot:
            notes.append(f"{case_id}/{kind}: run 2 flagged the background as possibly revealing the ruling; left out")
        if flagged != pilot:
            continue
        decided = info.get("decision_date") or case.data.get("decision_date")
        seen_by = tuple(sorted(
            family for family, cutoff in cutoffs.items()
            if cutoff is None or date.fromisoformat(decided) <= date.fromisoformat(cutoff) + timedelta(days=buffer_days)))
        doc = Doc.of(case.facts)
        items.append(Item(
            item_id=f"run2/{case_id}/{kind}", ref=f"{case.case_ref}-{kind[:3]}", kind=kind, setting=OPINION_SETTING,
            claimant="the plaintiff", respondent="a defendant", complaint=doc, contract=doc, source="opinion",
            court={"disposition": disposition, "ground": ground, "decided": decided,
                   "survivor_notes": sorted(n for n in entry["notes"] if n)},
            author_expects=None, may_have_seen=seen_by,
        ))
    return items, notes


def registration_check(root: Path) -> tuple[str | None, list[str]]:
    """For a backtest repository: when it was registered, and anything that says the reading code
    being run now is not the code it froze. The kit's own `score` checks everything else about the
    registration; here only what this experiment relies on is checked: that the registration exists,
    that every code file in the repository is as registered (the kit's own `frozen_code`), and that
    the code being run is that repository's own."""
    try:
        registration = json.loads((root / "backtest" / "registration.json").read_text(encoding="utf-8"))
        when = str(registration["registered_at_utc"])
        frozen = registration["code_sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None, ["no readable registration in this repository"]
    from backtest.score import Paths, frozen_code
    problems = []
    now = frozen_code(Paths(root, root))
    changed = sorted(f for f in set(now) | set(frozen) if now.get(f) != frozen.get(f))
    if changed:
        problems.append(f"files differ from the registered versions: {', '.join(changed[:5])}")
    here = Path(__file__).resolve().parent.parent
    if here != root.resolve():
        problems.append("the experiment is not being run from the registered repository's own code")
    return when, problems


# Reasons the kit gives when its labellers do not agree there is exactly one count of a kind. An
# agreement run does without an agreed ruling, but not without agreement on which claim it is.
COUNT_IDENTITY_REASONS = frozenset({
    "a labeler found more than one count of this kind", "a labeler found no count of this kind",
    "labelers point to different counts",
    "fewer than two other families labelled a count of this kind with a quote from the text",
})


def kit_items(root: Path, pilot: bool = False, need_ruling: bool = True,
              exclude: frozenset[str] = frozenset()) -> tuple[list[Item], list[str]]:
    """Items from a fresh backtest repository that has been through the kit's steps 1 to 4 (case
    files, screening, labelling, registration) and no further. What the court did is worked out by
    the kit's own rules from its labeller runs: at least two vendor families give the same ruling
    and none dissents. A case flagged by the kit's blinding checks is left out (with `pilot`, only
    those are used)."""
    from backtest.schema import label_consensus, load_models as kit_models
    from backtest.score import Paths, derive_case, load_cases, read_runs
    paths = Paths(root, root)
    models, buffer_days, problems = kit_models(paths.models)
    notes = [f"models: {p}" for p in problems]
    cases, more = load_cases(paths)
    notes += more
    runs, _, damaged = read_runs(paths)
    notes += [f"runs/{name}: {why}" for name, why in sorted(damaged.items())]
    items: list[Item] = []
    for case_id, case in sorted(cases.items()):
        if case_id in exclude:
            notes.append(f"{case_id}: already read in an earlier run; left out")
            continue
        derived = derive_case(case, runs, models)
        for claim in derived["claims"]:
            kind = claim["category"]
            if kind not in SCORED_KINDS:     # estoppel is not read in a kit run until it is redesigned
                continue
            label = label_consensus(claim["labels_by_family"], exclude_family=None)
            if need_ruling and not label["confirmed"]:
                notes.append(f"{case_id}/{kind}: no agreed ruling ({label['why_not']}); left out")
                continue
            if need_ruling and label["disposition"] not in ("dismissed", "survived"):
                notes.append(f"{case_id}/{kind}: disposition {label['disposition']}; left out")
                continue
            if not label["confirmed"] and label["why_not"] in COUNT_IDENTITY_REASONS:
                notes.append(f"{case_id}/{kind}: labellers do not agree there is exactly one such count ({label['why_not']}); left out")
                continue
            if not label["confirmed"]:
                # An agreement run needs only that two labeller families found exactly one count of this
                # kind (the kit's own rule for carrying a claim forward); what the court did is unknown.
                label = dict(label, disposition="unknown", ground=None, survivor_note=None)
            flagged = bool(derived["blinding_flags"])
            if flagged and not pilot:
                notes.append(f"{case_id}/{kind}: the kit flagged the background as possibly revealing the ruling; left out")
            if flagged != pilot:
                continue
            decided = derived["decision_date"]
            seen_by = tuple(sorted({
                spec["family"] for spec in models.values()
                if spec.get("training_cutoff") is None
                or date.fromisoformat(decided) <= date.fromisoformat(spec["training_cutoff"]) + timedelta(days=buffer_days)}))
            doc = Doc.of(case.facts)
            items.append(Item(
                item_id=f"kit/{case_id}/{kind}", ref=f"{case.case_ref}-{kind[:3]}", kind=kind, setting=OPINION_SETTING,
                claimant="the plaintiff", respondent="a defendant", complaint=doc, contract=doc, source="opinion",
                court={"disposition": label["disposition"], "ground": label["ground"], "decided": decided,
                       "court": case.data["court"],
                       "survivor_notes": [label["survivor_note"]] if label["survivor_note"] else []},
                author_expects=None, may_have_seen=seen_by,
            ))
    return items, notes


def practice_items(root: Path = ROOT) -> list[Item]:
    briefs = json.loads((root / "eval_raw" / "RAW_BRIEFS.json").read_text(encoding="utf-8"))
    contract_text = json.loads((root / "eval_raw" / "RAW_CONTRACT_AND_AUTHORITIES.json").read_text(encoding="utf-8"))["raw_contract_prose"]
    contract = Doc.of(contract_text)
    items = []
    for group, docket_id, kind, expects in PRACTICE:
        docket = next(d for d in briefs[group] if d["docket_id"] == docket_id)
        items.append(Item(
            item_id=f"practice/{group}_{docket_id}/{kind}", ref=f"practice-{group[:3]}-{docket_id}-{kind[:3]}", kind=kind,
            setting=DISPUTE_SETTING, claimant="the Founder", respondent="the Company and its lead investor",
            complaint=Doc.of(docket["founder_brief"]), contract=contract, source="practice", court=None,
            author_expects=expects,
        ))
    return items


def find_prompt(item: Item) -> str:
    return build_find_prompt(item.kind, item.ref, item.setting, item.claimant, item.respondent, item.complaint, item.contract)


def decide_prompt(item: Item, found: dict[str, Any]) -> str:
    return build_decide_prompt(item.kind, item.ref, item.setting, item.claimant, item.respondent,
                               item.complaint, item.contract, found)


def recorded(out: Path, models: dict[str, dict[str, Any]]) -> tuple[dict[tuple[str, str], dict], list[str]]:
    """The first recorded read by each listed model of each prompt: {(model, prompt): record}."""
    notes: list[str] = []
    first: dict[tuple[str, str], tuple[str, str, dict]] = {}
    folder = out / "runs"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if path.is_symlink() or verify_record(path, check_prompt_file=False):
            notes.append(f"runs/{path.name}: record is damaged or not a plain file; not used")
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        spec = models.get(record.get("model_label"))
        if spec is None or record.get("command") != spec["command"] or not record.get("ok"):
            continue    # another model, another command, or a command that failed: not a read
        key = (record["model_label"], record["prompt"])
        stamp = (str(record.get("started_at_utc")), path.name)
        if key not in first or stamp < first[key][:2]:
            first[key] = (*stamp, record)
    return {key: value[2] for key, value in first.items()}, notes


def vendors_of(models: dict[str, dict[str, Any]]) -> dict[str, str]:
    """One model per vendor: the first listed."""
    chosen: dict[str, str] = {}
    for name, spec in models.items():
        chosen.setdefault(spec["family"], name)
    return chosen


def _reads(step: str, item: Item, prompt: str, vendors: dict[str, str], records: dict, found: dict | None = None):
    usable: dict[str, Any] = {}
    notes: dict[str, list[str]] = {}
    missing: list[str] = []
    for vendor, model in vendors.items():
        record = records.get((model, prompt))
        if record is None:
            missing.append(model)
            continue
        parsed, problems = parse_answer(record.get("response", ""))
        if step == "find":
            cleaned, more = check_find(parsed, item.complaint, item.contract)
        else:
            cleaned, more = check_decide(item.kind, parsed, found)
        notes[vendor] = problems + more if cleaned is not None else ["unusable: " + "; ".join(problems + more)]
        if cleaned is not None:
            usable[vendor] = cleaned
    return usable, notes, missing


def chance_of_pointing_together(item_id: str, primaries: dict[str, tuple[int, int]], length: int) -> float:
    """How often two of these passages would point at the same text if each were moved a random
    distance (up to CHANCE_SHIFT pieces either way) from where its reader put it. The draws are
    fixed by the item's name, so the number is the same on every run."""
    rng = random.Random(f"chance:{item_id}")
    spans = list(primaries.values())
    hits = 0
    for _ in range(CHANCE_DRAWS):
        moved = []
        for start, end in spans:
            size = end - start
            room = max(1, length - size)       # wraps round the ends, so passages do not pile up at the top
            new = (start - 1 + rng.randint(-CHANCE_SHIFT, CHANCE_SHIFT)) % room + 1
            moved.append((new, new + size))
        hits += any(same_text(a, b) for i, a in enumerate(moved) for b in moved[i + 1:])
    return hits / CHANCE_DRAWS


def assess(item: Item, vendors: dict[str, str], records: dict) -> dict[str, Any]:
    """Everything known about one item from the recorded reads, and which reads are still missing."""
    prompt = find_prompt(item)
    finds, find_notes, find_missing = _reads("find", item, prompt, vendors, records)
    out: dict[str, Any] = {
        "item": item.item_id, "kind": item.kind, "source": item.source, "court": item.court,
        "author_expects": item.author_expects, "vendors_that_may_have_seen_the_opinion": list(item.may_have_seen),
        "pieces": {"complaint": len(item.complaint), "contract": len(item.contract)},
        "find": {"readers": sorted(finds), "notes": find_notes, "picks": finds},
        "unusable": {"find": sorted(v for v, n in find_notes.items() if v not in finds), "decide": []},
        "clipped": sorted(v for v, n in find_notes.items() if any("clipped" in x for x in n)),
        "todo": [("find", m, prompt) for m in find_missing],
    }
    if find_missing:
        out["state"] = "waiting_for_find"
        return out
    primaries = {v: f["complaint"][0] for v, f in finds.items() if f["complaint"]}
    spans = list(primaries.values())
    out["complaint_pointing"] = {
        "main_passages": primaries,
        "two_vendors_point_at_the_same_text": any(same_text(a, b) for i, a in enumerate(spans) for b in spans[i + 1:]),
        "every_vendor_found_none": len(finds) == len(vendors) and not primaries,
        "by_chance": chance_of_pointing_together(item.item_id, primaries, len(item.complaint)) if len(primaries) >= 2 else 0.0,
    }
    found = combine_find(finds)
    out["found"] = {
        "complaints": {k: {"pieces": list(g.span), "vendors": list(g.readers)} for k, g in found["complaints"].items()},
        "complaints_pointed_at_by_one": [{"pieces": list(g.span), "vendors": list(g.readers)}
                                         for g in found["complaints_pointed_at_by_one"]],
        "candidates": {c: {"pieces": list(g.span), "vendors": list(g.readers)} for c, g in found["candidates"].items()},
        "candidates_dropped": found["candidates_dropped"], "nobody_nominated": found["nobody_nominated"],
    }
    decides: dict[str, Any] = {}
    if found["complaints"] and found["candidates"]:
        prompt2 = decide_prompt(item, found)
        decides, decide_notes, decide_missing = _reads("decide", item, prompt2, vendors, records, found)
        out["decide"] = {"readers": sorted(decides), "notes": decide_notes, "answers": decides}
        out["unusable"]["decide"] = sorted(v for v in decide_notes if v not in decides)
        if decide_missing:
            out["todo"] = [("decide", m, prompt2) for m in decide_missing]
            out["state"] = "waiting_for_decide"
            return out
    out["combined"] = combine_decide(item.kind, found, decides)
    out["fails_without_a_vendor_that_may_have_seen_it"] = fails_without_remembering_vendor(item, found, decides)
    out["result"] = out["combined"]["claim"]
    cells = [c for p in out["combined"]["per_complaint"].values() for c in p["cells"].values()]
    out["reached_the_second_step"] = bool(found["complaints"]) and (
        found["nobody_nominated"] or any(len(c["votes"]) >= VOTES_TO_CONCLUDE for c in cells))
    out["state"] = "done"
    out["against_court"] = against_court(item, out["result"])
    return out


def against_court(item: Item, result: str) -> str | None:
    """wrong_fail: the steps say the contract's words dispose of the claim, and the court let it go on.
    caught: the court dismissed on a contract ground and the steps say the same.
    not_caught: the court dismissed on a contract ground and the steps leave it open (named, not wrong).
    ok: the court let the claim go on and the steps leave it open. None: nothing to compare."""
    if item.court is None:
        return None
    fails = result in FAILS
    if item.court["disposition"] not in ("survived", "dismissed"):
        return None
    if item.court["disposition"] == "survived":
        return "wrong_fail" if fails else "ok"
    if item.court["ground"] in NO_GAP_GROUNDS | GOVERNS_GROUNDS:
        return "caught" if fails else "not_caught"
    return "dismissed_on_another_ground"


def _tally(values: list[str]) -> dict[str, int]:
    return {name: values.count(name) for name in sorted(set(values))}


def counts_for_courts(row: dict[str, Any]) -> bool:
    """Whether a row counts toward the conclusions: an opinion, a scored kind of claim, and decided
    after the training cutoff plus the buffer of all vendors but at most one. Every result needs all
    three vendors to agree, so one vendor remembering a ruling cannot settle or open a claim alone;
    how that vendor's answers differ from the other two is reported."""
    return (row["source"] == "opinion" and row["kind"] in SCORED_KINDS
            and len(row["vendors_that_may_have_seen_the_opinion"])
            <= THRESHOLDS["vendors_that_may_have_seen_an_opinion_at_most"])


MIN_CANDIDATES_FOR_AGREEMENT = 3   # with fewer passages to choose from, agreement says little


def fails_without_remembering_vendor(item: Item, found: dict[str, Any], decides: dict[str, Any]) -> bool:
    """Whether the claim would come out as failing if a vendor that may have seen the opinion had
    answered like one of the other two (either one). Used so that a vendor remembering a survival
    cannot, by keeping a claim open on its own, make "no wrong fails" look better than it is."""
    for vendor in item.may_have_seen:
        if vendor not in decides:
            continue
        for stand_in in [v for v in decides if v != vendor]:
            swapped = dict(decides, **{vendor: decides[stand_in]})
            if combine_decide(item.kind, found, swapped)["claim"] in FAILS:
                return True
    return False


def question_agreement(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """For version-3 answers: on each agreed decisive passage, how often all three vendors gave the
    same answer to each question that applied to all three. Reported only; says which question
    the vendors split on."""
    tally: dict[str, list[int]] = {}
    for r in rows:
        raw = {v: d.get("raw", {}) for v, d in r.get("decide", {}).get("answers", {}).items()}
        for kid, p in r.get("combined", {}).get("per_complaint", {}).items():
            cid = p["decisive"]
            if cid is None:
                continue
            cells = [raw.get(v, {}).get(cid, {}).get(kid) for v in raw]
            cells = [c for c in cells if isinstance(c, dict)]
            if len(cells) < VOTES_TO_CONCLUDE:
                continue
            for q in ("about", "does", "choice", "standard", "applies"):
                said = [_plain(c.get(q)) for c in cells]
                if all(said):
                    entry = tally.setdefault(q, [0, 0])
                    entry[0] += len(set(said)) == 1
                    entry[1] += 1
    return {q: {"all_same": same, "of": of} for q, (same, of) in sorted(tally.items())}


def lone_dissents(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """For each vendor, how often it alone differed from the other two, by channel: its answer on an
    agreed decisive passage (more settling or more open), its decisive pick (another passage or
    "none" where the other two agreed), a discretion or condition answer nobody else gave, and
    passages it alone listed as relied on. A vendor that may have seen an opinion and remembers how
    it came out would show up here."""
    settling = set(SETTLING)
    out: dict[str, dict[str, int]] = {}
    seen_by: dict[str, int] = {}

    def add(vendor: str, key: str) -> None:
        entry = out.setdefault(vendor, {"answer_more_settling": 0, "answer_more_open": 0, "answer_other": 0,
                                        "decisive_pick": 0, "opening_answer": 0, "relies_on": 0})
        entry[key] += 1

    for r in rows:
        for vendor in r["vendors_that_may_have_seen_the_opinion"]:
            seen_by[vendor] = seen_by.get(vendor, 0) + 1
        if "combined" not in r:
            continue
        answers = r.get("decide", {}).get("answers", {})
        for kid, p in r["combined"]["per_complaint"].items():
            picks = p["decisive_picks"]
            for vendor, pick in picks.items():
                others = [x for v, x in picks.items() if v != vendor]
                if len(others) == 2 and others[0] == others[1] != pick:
                    add(vendor, "decisive_pick")
            for cid, cell in p["cells"].items():
                votes = cell["votes"]
                for vendor, answer in votes.items():
                    others = [a for v, a in votes.items() if v != vendor]
                    if len(others) != 2 or others[0] != others[1] or answer == others[0]:
                        continue
                    if answer in ("permits_at_discretion", "condition"):
                        add(vendor, "opening_answer")
                    if cid == p["decisive"]:
                        add(vendor, "answer_more_settling" if answer in settling and others[0] not in settling
                            else "answer_more_open" if answer not in settling and others[0] in settling else "answer_other")
            listed = {v: set(d.get("relies_on", {}).get(kid, [])) for v, d in answers.items()}
            for vendor, mine in listed.items():
                if mine - set().union(*(x for v, x in listed.items() if v != vendor)):
                    add(vendor, "relies_on")
    return {"by_vendor": out, "items_each_vendor_may_have_seen": seen_by}


def decisive_chance(candidates: int) -> float:
    """The chance that at least two of three readers make the same pick if each picks at random
    among `candidates` passages and "none"."""
    k = candidates + 1
    return 1 - k * (k - 1) * (k - 2) / k ** 3


def summarize(rows: list[dict[str, Any]], vendors: dict[str, str], purpose: str = "full") -> dict[str, Any]:
    """`purpose` "agreement": a run on opinions the vendors may have seen, which can only say whether
    the readers agree. Every implied-covenant opinion counts for the agreement and pointing rules,
    and nothing is concluded about what courts did; those numbers are reported only."""
    def counts(row: dict[str, Any]) -> bool:
        if purpose == "agreement":
            return row["source"] == "opinion" and row["kind"] in SCORED_KINDS
        return counts_for_courts(row)

    done = [r for r in rows if r["state"] == "done"]

    def pointing(source: str) -> dict[str, Any]:
        mine = [r for r in done if r["source"] == source and (source != "opinion" or counts(r))]
        tried = [r for r in mine if not r["complaint_pointing"]["every_vendor_found_none"]]
        agreed = [r for r in tried if r["complaint_pointing"]["two_vendors_point_at_the_same_text"]]
        chance = sum(r["complaint_pointing"]["by_chance"] for r in tried) / len(tried) if tried else 0.0
        return {"items": len(mine), "every_vendor_found_none": len(mine) - len(tried),
                "two_vendors_main_passages_point_at_the_same_text": len(agreed), "of": len(tried),
                "share": round(len(agreed) / len(tried), 3) if tried else None, "share_expected_by_chance": round(chance, 3)}

    per_item = []
    cell_votes = {"cells_with_three_answers": 0, "some_vendor_thought_it_relevant": 0, "of_those_all_same": 0}
    scored = [r for r in done if counts(r)]
    decided = [r for r in scored if "decide" in r]
    named_items, agreed_items, chance, read_same, all_none, none_override, few_candidates = 0, 0, 0.0, 0, 0, 0, 0
    with_agreed: list[str] = []
    for r in decided:
        complaints = list(r["combined"]["per_complaint"].values())
        none_override += sum(1 for p in complaints if p["none_despite_a_settling_reading"])
        if complaints and all(len(p["decisive_picks"]) >= VOTES_TO_CONCLUDE and set(p["decisive_picks"].values()) == {NONE}
                              for p in complaints):
            all_none += 1
            continue
        if len(r["found"]["candidates"]) < MIN_CANDIDATES_FOR_AGREEMENT:
            few_candidates += 1          # left out of the agreement share, kept for the read-the-same measure
        else:
            named_items += 1
            chance += decisive_chance(len(r["found"]["candidates"]))
            agreed_items += all(p["decisive"] is not None for p in complaints)
        for p in complaints:
            if p["decisive"] is not None:
                with_agreed.append(r["item"])
                votes = p["cells"][p["decisive"]]["votes"]
                read_same += len(votes) >= VOTES_TO_CONCLUDE and len(set(votes.values())) == 1
    for r in scored:
        cells = [c for p in r["combined"]["per_complaint"].values() for c in p["cells"].values()
                 if len(c["votes"]) >= VOTES_TO_CONCLUDE]
        spoke = [c for c in cells if any(v != "not_about_this" for v in c["votes"].values())]
        same = [c for c in spoke if len(set(c["votes"].values())) == 1]
        cell_votes["cells_with_three_answers"] += len(cells)
        cell_votes["some_vendor_thought_it_relevant"] += len(spoke)
        cell_votes["of_those_all_same"] += len(same)
        if spoke:
            per_item.append(len(same) / len(spoke))
    opinions = scored
    survived = [r for r in opinions if r["court"]["disposition"] == "survived"]
    on_ground = [r for r in opinions if r["against_court"] in ("caught", "not_caught")]
    reads = {v: 0 for v in vendors}
    bad = {v: 0 for v in vendors}
    for r in rows:
        for step in ("find", "decide"):
            if step == "decide" and "decide" not in r:
                continue
            for v in vendors:
                answered = v in r[step]["notes"] or v in r[step]["readers"]
                reads[v] += answered
                bad[v] += v in r["unusable"][step]
    dropped = {v: sum(sum(1 for n in r.get("decide", {}).get("notes", {}).get(v, []) if n.endswith("no usable answer"))
                      for r in rows) for v in vendors}
    unusable = {v: {"reads": reads[v], "unusable": bad[v], "share": round(bad[v] / reads[v], 3) if reads[v] else None,
                    "cells_with_no_usable_answer": dropped[v],
                    "finds_with_a_clipped_passage": sum(1 for r in rows if v in r["clipped"])}
                for v in vendors}
    summary: dict[str, Any] = {
        "vendors": len(vendors), "items": len(rows), "items_done": len(done),
        "items_that_count": len(scored),
        "items_reported_only_because_a_vendor_may_have_seen_the_opinion": sum(
            1 for r in done if r["source"] == "opinion" and r["kind"] in SCORED_KINDS and not counts(r)),
        "unusable_answers": unusable,
        "complaint_pointing": {"opinions": pointing("opinion"), "practice": pointing("practice")},
        "decisive": {"items_that_reached_the_second_step": len(decided),
                     "items_where_all_three_said_none_for_every_complaint": all_none,
                     "items_left_out_with_fewer_than_three_passages": few_candidates,
                     "items_where_some_passage_was_named": named_items,
                     "of_those_every_complaint_has_a_passage_two_vendors_named": agreed_items,
                     "share": round(agreed_items / named_items, 3) if named_items else None,
                     "share_expected_by_chance": round(chance / named_items, 3) if named_items else None,
                     "none_picked_despite_a_settling_reading": none_override,
                     "agreed_decisive_passages": len(with_agreed),
                     "of_those_read_the_same_by_all_three": read_same,
                     "share_read_the_same": round(read_same / len(with_agreed), 3) if with_agreed else None},
        "answers_on_every_passage_including_all_not_about_reported_only": {
            "cells_with_three_answers": cell_votes["cells_with_three_answers"],
            "all_same": sum(1 for r in scored for p in r.get("combined", {}).get("per_complaint", {}).values()
                            for c in p["cells"].values()
                            if len(c["votes"]) >= VOTES_TO_CONCLUDE and len(set(c["votes"].values())) == 1)},
        "answers_on_every_relevant_passage_reported_only": {
            **cell_votes, "items_with_a_relevant_passage": len(per_item),
            "mean_share_all_same_per_item": round(sum(per_item) / len(per_item), 3) if per_item else None},
        "results": {"opinions": _tally([r["result"] for r in opinions]),
                    "reported_only": [{"item": r["item"], "court": r["court"], "result": r["result"]}
                                      for r in done if r["source"] == "opinion" and not counts(r)],
                    "practice": [{"item": r["item"], "author_expects": r["author_expects"], "result": r["result"]}
                                 for r in done if r["source"] == "practice"]},
        "against_court": {
            "surviving_claims": [{"item": r["item"], "result": r["result"], "against_court": r["against_court"],
                                  "reached_the_second_step": r["reached_the_second_step"],
                                  "run_2_notes": r["court"]["survivor_notes"],
                                  "vendors_that_may_have_seen_the_opinion": r["vendors_that_may_have_seen_the_opinion"]}
                                 for r in survived],
            "wrong_fails": sum(1 for r in survived if r["against_court"] == "wrong_fail"),
            "surviving_claims_kept_open_only_by_a_vendor_that_may_have_seen_them": [
                r["item"] for r in survived if r["against_court"] == "ok" and r.get("fails_without_a_vendor_that_may_have_seen_it")],
            "surviving_claims_narrowed": sum(1 for r in survived if r["result"] == "narrowed"),
            "surviving_claims_that_reached_the_second_step": sum(1 for r in survived if r["reached_the_second_step"]),
            "by_court": {name: {"survived": sum(1 for r in survived if (r["court"].get("court") or "") == name),
                                "dismissed_on_a_contract_ground": sum(1 for r in on_ground if (r["court"].get("court") or "") == name),
                                "caught": sum(1 for r in on_ground if (r["court"].get("court") or "") == name
                                              and r["against_court"] == "caught")}
                         for name in sorted({r["court"].get("court") or "" for r in opinions})},
            "dismissed_on_a_contract_ground": len(on_ground),
            "caught": sum(1 for r in on_ground if r["against_court"] == "caught"),
            "results_of_those_not_caught": _tally([r["result"] for r in on_ground if r["against_court"] == "not_caught"]),
            "settled_despite_a_lone_discretion_or_condition_answer_elsewhere": [
                r["item"] for r in opinions if any(p["lone_opening_answer_elsewhere"] for p in r["combined"]["per_complaint"].values())],
        },
        "thresholds_written_before_any_run": THRESHOLDS,
    }
    summary["lone_dissent_on_agreed_decisive_passages"] = lone_dissents(scored)
    summary["questions_on_agreed_decisive_passages"] = question_agreement(scored)
    summary["purpose"] = purpose
    summary["conclusions"] = conclusions(summary, len(done) == len(rows))
    return summary


def conclusions(summary: dict[str, Any], complete: bool) -> dict[str, Any]:
    """Apply the rules written before the run. Each value is true, false, or a sentence saying why
    the run cannot answer that question."""
    t = THRESHOLDS
    if not complete:
        return {"run": "not complete: some reads are missing"}
    if summary["vendors"] < VOTES_TO_CONCLUDE:
        return {"run": f"void: fewer than {VOTES_TO_CONCLUDE} vendors"}
    worst = max((u["share"] or 0.0) for u in summary["unusable_answers"].values())
    if worst > t["unusable_share_for_one_vendor_that_voids_the_run"]:
        return {"run": f"void: one vendor's answers were unusable {worst:.0%} of the time"}
    court, decisive, pointing = summary["against_court"], summary["decisive"], summary["complaint_pointing"]["opinions"]
    out: dict[str, Any] = {"run": "usable"}
    if summary.get("purpose") == "agreement":
        out["no_wrong_fails"] = "not asked: an agreement run, on opinions the vendors may have seen"
    elif court["wrong_fails"] > t["wrong_fails_on_surviving_claims_allowed"]:
        out["no_wrong_fails"] = False
    elif court["surviving_claims_kept_open_only_by_a_vendor_that_may_have_seen_them"]:
        out["no_wrong_fails"] = ("cannot say: a surviving claim stayed open only because of a vendor that may have "
                                 "seen the ruling")
    elif court["surviving_claims_that_reached_the_second_step"] < t["surviving_claims_that_must_reach_the_second_step"]:
        out["no_wrong_fails"] = "cannot say: too few surviving claims reached the second step"
    elif court["caught"] < t["contract_ground_dismissals_that_must_be_caught"]:
        out["no_wrong_fails"] = "cannot say: the steps hardly ever said a claim fails, so not failing the surviving ones shows nothing"
    else:
        out["no_wrong_fails"] = True
    if decisive["items_where_some_passage_was_named"] < t["items_needed_for_agreement_rules"]:
        out["decisive_passage_agreed"] = "cannot say: too few items where readers named a passage"
        out["decisive_passage_read_the_same"] = "cannot say: too few items where readers named a passage"
    else:
        out["decisive_passage_agreed"] = (
            decisive["share"] - decisive["share_expected_by_chance"] >= t["decisive_agreement_margin_over_chance_needed"])
        if decisive["agreed_decisive_passages"] < t["items_needed_for_agreement_rules"]:
            out["decisive_passage_read_the_same"] = "cannot say: too few agreed decisive passages"
        else:
            out["decisive_passage_read_the_same"] = (
                decisive["share_read_the_same"] >= t["share_of_agreed_decisive_passages_read_the_same_needed"])
    if pointing["share"] is None:
        out["complaint_pointing_beats_chance"] = "cannot say: no opinion had a complaint to point at"
    else:
        out["complaint_pointing_beats_chance"] = (
            pointing["share"] - pointing["share_expected_by_chance"] >= t["complaint_pointing_margin_over_chance_needed"])
    return out


def _load_any_models(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The flow's model list, or a backtest kit's (which also has tools and training cutoffs)."""
    models, problems = load_models(path)
    if not problems:
        return models, []
    from backtest.schema import load_models as kit_models
    kit, _, kit_problems = kit_models(path)
    return ({name: {"family": spec["family"], "command": spec["command"]} for name, spec in kit.items()}, [])\
        if not kit_problems else (models, problems)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Try the two reading steps on real text (an experiment).")
    parser.add_argument("action", choices=("plan", "run", "report"))
    parser.add_argument("--source", choices=("run2", "kit"), default="run2",
                        help="run2: backtest run 2's report (already used up as evidence); kit: a fresh, registered "
                             "backtest repository, whose own model list is used")
    parser.add_argument("--purpose", choices=("full", "agreement"), default="full",
                        help="agreement: on opinions the vendors may have seen; only reader agreement is concluded")
    parser.add_argument("--exclude-cases-in", dest="exclude_cases_read_in", action="append",
                        help="a REPORT.json of an earlier run; its cases are left out (repeatable)")
    parser.add_argument("--only-cases-in", dest="only_cases_in", action="append",
                        help="a REPORT.json of an earlier run; only its cases are used (repeatable)")
    parser.add_argument("--pilot", action="store_true",
                        help="use only the opinions left out of the experiment, to see whether answers are usable")
    parser.add_argument("--backtest-root", required=True, help="a checkout of the run-2 backtest repository")
    parser.add_argument("--models-file", help="models to use, in the format of flow/MODELS.json")
    parser.add_argument("--out", help="folder for run records and the report")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--max-calls", type=int, default=140, help="stop before making more model calls than this")
    args = parser.parse_args(argv)

    root = Path(args.backtest_root)
    registered_at = None
    if args.source == "kit":
        registered_at, problems = registration_check(root)
        if problems:
            raise SystemExit("not run: " + "; ".join(problems))
        exclude = frozenset()
        for path in args.exclude_cases_read_in or []:
            read = json.loads(Path(path).read_text(encoding="utf-8"))
            exclude |= {row["item"].split("/")[1] for row in read.get("rows", [])}
        items, notes = kit_items(root, pilot=args.pilot, need_ruling=args.purpose != "agreement", exclude=exclude)
        only = set()
        for path in args.only_cases_in or []:
            read = json.loads(Path(path).read_text(encoding="utf-8"))
            only |= {row["item"].split("/")[1] for row in read.get("rows", [])}
        if only:
            items = [i for i in items if i.item_id.split("/")[1] in only]
        if args.pilot and len(items) < THRESHOLDS["pilot_items_needed"]:
            raise SystemExit(f"the pilot needs at least {THRESHOLDS['pilot_items_needed']} left-out opinions and this "
                             f"repository has {len(items)}; use the fallback in reading/README.md")
    else:
        items, notes = run2_items(root, pilot=args.pilot)
        items += [] if args.pilot else practice_items()
    if args.action == "plan":
        for item in items:
            court = (f"{item.court['disposition']} ({item.court['ground'] or ', '.join(item.court['survivor_notes'])})"
                     if item.court else f"author expects {item.author_expects}")
            size = f"{len(item.complaint)}" if item.complaint is item.contract else f"{len(item.complaint)} + {len(item.contract)}"
            print(f"{item.item_id:<52} {size:>9} pieces  {court}")
        print(f"{len(items)} items; at most {len(items) * 2} calls per vendor")
        for note in notes:
            print("note:", note)
        return 0
    if args.source == "kit":
        if args.models_file:
            parser.error("in kit mode the registered backtest/MODELS.json is used; --models-file is refused")
        args.models_file = str(root / "backtest" / "MODELS.json")
    if not args.models_file or not args.out:
        parser.error("--models-file and --out are needed")
    if args.source == "kit" and Path(args.out).resolve().is_relative_to(root.resolve()):
        parser.error("--out must be outside the registered repository, which must not change after registration")
    models, problems = _load_any_models(Path(args.models_file))
    if problems:
        raise SystemExit("models file: " + "; ".join(problems))
    vendors = vendors_of(models)
    if len(vendors) < VOTES_TO_CONCLUDE:
        raise SystemExit(f"the models file must list models from at least {VOTES_TO_CONCLUDE} vendors")
    out = Path(args.out)
    records, more = recorded(out, models)
    early = [k for k, rec in records.items() if registered_at and str(rec.get("started_at_utc")) <= registered_at]
    if early:
        raise SystemExit(f"not used: {len(early)} recorded reads are stamped before the registration")
    if args.action == "run":
        made = 0
        for step in ("find", "decide"):
            rows = [assess(item, vendors, records) for item in items]
            todo = [(row["item"], *t) for row in rows for t in row["todo"] if t[0] == step]
            if made + len(todo) > args.max_calls:
                print(f"{len(todo)} more calls would pass --max-calls {args.max_calls}; stopping")
                return 2

            def call(job: tuple[str, str, str, str]) -> str:
                item_id, step_name, model, prompt = job
                spec = models[model]
                path = run_model(prompt, model, spec["command"], out / "runs", purpose=f"reading/{step_name}/{item_id}",
                                 meta={"step": step_name, "family": spec["family"], "item": item_id})
                return path.name

            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
                for name in pool.map(call, todo):
                    print("recorded", name)
            made += len(todo)
            records, more = recorded(out, models)
        print(f"{made} calls made")
    rows = [assess(item, vendors, records) for item in items]
    for row in rows:
        row["todo"] = [[step, model] for step, model, _ in row["todo"]]
    summary = summarize(rows, vendors, purpose=args.purpose)
    if args.pilot:      # a pilot answers one question only: are the models' answers usable?
        summary = {"pilot": True, "items": summary["items"], "items_done": summary["items_done"],
                   "unusable_answers": summary["unusable_answers"]}
    report = {"vendors": vendors, "summary": summary, "notes": notes + more, "rows": rows}
    out.mkdir(parents=True, exist_ok=True)
    (out / "REPORT.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=1))
    waiting = [r["item"] for r in rows if r["state"] != "done"]
    if waiting:
        print(f"{len(waiting)} items still waiting for reads (a model command failed?): run again")
    return 0 if not waiting else 3


if __name__ == "__main__":
    sys.exit(main())
