"""Register and score the backtest. See backtest/PROTOCOL.md for the method and its limits.

    python3 -m backtest.score check                        # validate the case files
    python3 -m backtest.score prompt screen <case_id>      # prompt for a screener (FACTS region)
    python3 -m backtest.score prompt label <case_id>       # prompt for a labeler (ANALYSIS region)
    python3 -m backtest.score register [--supersede]       # freeze everything before formalizing
    python3 -m backtest.score prompt formalize <case_id>   # prompt for a formalizer (needs registration)
    python3 -m backtest.score score                        # compare the engine with the courts

    python3 -m backtest.score run <role> <case_id> <model> # make one recorded run the right way
    python3 -m backtest.score try <model>                  # check a model's command works; records nothing
    python3 -m backtest.score score --data <their clone>   # an outsider: score their records with YOUR copy of the kit

Run these from the repository root.

REGISTERED is a self-check, not a proof. It means: nothing the kit froze at registration has
changed and all of it is committed; every run record added since is intact, and each scored
formalizer record first appears in a commit later than one holding the current registration; no
compiled Python is committed; and no commit this checkout knows of (any branch, stash or reflog
entry) ever held a different version of a run record or more registrations than the generation
number says. It cannot show what was done off the books (pilot runs never saved, a
model command that quietly tries several answers), and anyone willing to forge records or doctor
their own machine can defeat it. In particular a file committed to the repository can change this
scorer before it checks anything, so an outsider should not run the operator's copy: they run
`score --data <clone of the operator's repository>` from their own copy of the published kit, and
compare the registration hash with the one posted in public before the formalizer ran.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from backtest.formalize import (
    build_formalize_prompt,
    build_label_prompt,
    build_screen_prompt,
    engine_result,
    validate_formalization,
)
from backtest.schema import (
    BY_SOURCE,
    GROUND_CATEGORY,
    GROUND_TO_RULE,
    ROLES_OF_RUN,
    ROOT,
    SCORED_CATEGORIES,
    LoadedCase,
    label_consensus,
    load_case,
    load_models,
    normalize_name,
    parse_json_response,
    says_ruling_revealed,
    sha256_bytes,
    sha256_file,
    labels_by_kind,
    validate_labels,
    validate_screen,
)
from harness.model_run import run_model, verify_record
from mechanism.rule_graph import RuleGraph, load_rule_graph

# Every file of the repository is frozen at registration, except hidden files and folders, compiled
# caches, and the data below, which is frozen file by file in its own right.
DATA_DIRS = ("backtest/cases", "backtest/opinions", "backtest/runs")
DATA_FILES = ("backtest/registration.json", "backtest/registration_history.jsonl", "backtest/REPORT.json", "backtest/MODELS.json")
KIT_PACKAGES = ("backtest/", "harness/", "mechanism/", "shared/")
SCORED = ("false_bar", "true_pass", "true_bar", "missed_bar", "barred_on_other_ground")
MISSES = ("missed_bar", "barred_on_other_ground")
UNUSABLE = ("formalization_invalid", "run_missing")
OUTCOMES = SCORED + UNUSABLE + ("outside_coverage", "barred_where_court_used_unmodelled_ground", "excluded_label", "excluded_blinding")
META_KEYS = ("generation", "supersedes_file_sha256", "registered_at_utc", "registration_sha256")


class Paths:
    """Where everything lives. Tests point `root` at a temporary folder and leave the code where it is."""

    def __init__(self, root: Path = ROOT, code_root: Path = ROOT) -> None:
        self.root = root
        self.code_root = code_root
        self.cases = root / "backtest" / "cases"
        self.runs = root / "backtest" / "runs"
        self.protocol = code_root / "backtest" / "PROTOCOL.md"
        self.models = root / "backtest" / "MODELS.json"
        self.registration = root / "backtest" / "registration.json"
        self.history = root / "backtest" / "registration_history.jsonl"


# ----------------------------------------------------------------------------- statistics


def _binom_cdf(x: int, n: int, p: float) -> float:
    """P(X <= x) for X ~ Binomial(n, p), summed in log space so large n does not overflow."""
    if x < 0:
        return 0.0
    if x >= n or p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    log_p, log_q = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(x + 1):
        total += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * log_p + (n - i) * log_q)
    return min(1.0, total)


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided binomial interval for k of n, as proportions."""
    if n == 0:
        return (0.0, 1.0)

    def solve(lower: bool) -> float:
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            below = (1 - _binom_cdf(k - 1, n, mid) < alpha / 2) if lower else (_binom_cdf(k, n, mid) > alpha / 2)
            lo, hi = (mid, hi) if below else (lo, mid)
        return (lo + hi) / 2

    return (0.0 if k == 0 else solve(True), 1.0 if k == n else solve(False))


def claims_needed_for_upper_bound(bound: float, alpha: float = 0.05) -> int:
    """How many independent claims with zero errors are needed for the interval's top to fall below `bound`."""
    return math.ceil(math.log(alpha / 2) / math.log(1 - bound))


def _rate(k: int, n: int) -> dict[str, Any]:
    lo, hi = clopper_pearson(k, n)
    # The interval is rounded outward, so rounding never makes it look tighter than it is.
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None,
            "ci95": [math.floor(lo * 1e4) / 1e4, math.ceil(hi * 1e4) / 1e4]}


# ----------------------------------------------------------------------------- loading


def load_cases(paths: Paths) -> tuple[dict[str, LoadedCase], list[str]]:
    cases: dict[str, LoadedCase] = {}
    problems: list[str] = []
    refs: dict[str, str] = {}
    for path in sorted(paths.cases.glob("*.json")) if paths.cases.is_dir() else []:
        case, errs = load_case(path, paths.root)
        problems.extend(errs)
        if case is None:
            continue
        if case.case_id in cases or case.case_ref in refs:
            problems.append(f"{path.name}: the same case_id or the same opinion appears in two case files")
            continue
        cases[case.case_id] = case
        refs[case.case_ref] = case.case_id
    return cases, problems


def read_runs(paths: Paths) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, str]]:
    """Everything in the runs folder.

    Returns (records, files, damaged): `records` are the intact, well-formed run records, oldest
    first; `files` maps every file in the folder to its hash; `damaged` maps each file that is not
    an intact, well-formed record to the reason. Nothing is silently skipped.
    """
    runs: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    damaged: dict[str, str] = {}
    if not paths.runs.is_dir():
        return runs, files, damaged
    for path in sorted(paths.runs.rglob("*")):
        name = path.relative_to(paths.runs).as_posix()
        if (path.is_dir() and not path.is_symlink()) or name == "README.md" or path.name.startswith("."):
            continue
        if path.is_symlink():
            files[name], damaged[name] = "symlink", "a link, not a file"
            continue
        try:
            files[name] = sha256_file(path)
        except OSError:
            damaged[name] = "cannot be read"
            continue
        if "/" in name or not name.endswith(".json"):
            damaged[name] = "not a run record in the top of the runs folder"
            continue
        try:
            errs = verify_record(path, paths.root, check_prompt_file=False)
            record = json.loads(path.read_text(encoding="utf-8")) if not errs else None
        except Exception as exc:  # a record no reader should trust, whatever went wrong
            errs, record = [f"unreadable: {type(exc).__name__}"], None
        if errs or record is None:
            damaged[name] = "; ".join(errs)[:300]
            continue
        try:
            when = datetime.datetime.fromisoformat(record.get("started_at_utc"))
        except (TypeError, ValueError):
            when = None
        purpose, meta, command = record.get("purpose"), record.get("meta"), record.get("command")
        role, _, case_id = purpose.partition(":") if isinstance(purpose, str) else ("", "", "")
        if when is None or when.tzinfo is None:
            damaged[name] = "no usable start time"
        elif role not in ROLES_OF_RUN or not case_id:
            damaged[name] = "purpose is not screen:<case_id>, label:<case_id> or formalize:<case_id>"
        elif not (meta is None or isinstance(meta, dict)) or not isinstance(command, list) or not isinstance(record.get("model_label"), str):
            damaged[name] = "meta, command or model label has the wrong form"
        else:
            runs.append({"file": name, "record": record, "when": when, "role": role, "case_id": case_id,
                         "model": normalize_name(record["model_label"])})
    runs.sort(key=lambda r: (r["when"], r["file"]))
    return runs, files, damaged


def _run_usable(run: dict[str, Any], prompt: str, need_no_tools: bool, models: dict[str, dict[str, Any]]) -> list[str]:
    record, errs = run["record"], []
    if run["model"] not in models:
        return ["the model is not in MODELS.json"]
    if record["command"] != models[run["model"]]["command"]:
        errs.append("the command is not the one registered for this model")
    if record["prompt"] != prompt:
        errs.append("the prompt sent is not the prompt this kit builds for the case")
    if need_no_tools and (record.get("meta") or {}).get("tools") != "none":
        errs.append("the run does not record tools=none")
    if record.get("ok") is not True:
        errs.append("the run failed")
    return errs


def _first_runs(runs: list[dict[str, Any]], role: str, case: LoadedCase, validate, prompt: str, need_no_tools: bool,
                models: dict[str, dict[str, Any]]) -> tuple[dict[str, Any], list[str], list[Any]]:
    """The FIRST run per model for a role and case, if it is usable: model -> cleaned response.

    Only a model's first run counts. If it is unusable the model contributes nothing for this case;
    a later retry is never substituted, so a run cannot be repeated until it comes out as wanted.
    Also returns notes, and whatever each first run answered, usable or not.
    """
    out: dict[str, Any] = {}
    seen: set[str] = set()
    notes: list[str] = []
    raw: list[Any] = []
    for run in runs:
        if run["role"] != role or run["case_id"] != case.case_id:
            continue
        if run["model"] in seen:
            notes.append(f"{run['file']}: NOT USED: a later {role} run of {run['model']}; only the first counts")
            continue
        seen.add(run["model"])
        response, parse_errs = parse_json_response(run["record"]["response"])
        raw.append((run["model"], response))
        errs = _run_usable(run, prompt, need_no_tools, models) or parse_errs
        cleaned, dropped = None, []
        if not errs:
            errs, cleaned, dropped = validate(case, response)
        if errs:
            notes.append(f"{run['file']}: NOT USED: " + "; ".join(errs[:3]))
        else:
            out[run["model"]] = cleaned
            notes += [f"{run['file']}: {d}" for d in dropped]
    return out, notes, raw


def derive_case(case: LoadedCase, runs: list[dict[str, Any]], models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Everything the kit works out for one case from its screener and labeler runs."""
    screens, notes, raw_screens = _first_runs(runs, "screen", case, validate_screen, build_screen_prompt(case), True, models)
    labelings, more, _ = _first_runs(runs, "label", case, validate_labels, build_label_prompt(case), False, models)
    notes += more
    # A screener that says the text gives the ruling away flags the case even if its run is otherwise unusable.
    flags = list(case.blinding_flags)
    flags += [f"screener {model} says the FACTS region reveals the ruling" for model, response in sorted(raw_screens, key=lambda x: x[0])
              if says_ruling_revealed(response)]
    screener_families = sorted({models[m]["family"] for m in screens})
    labeler_families = sorted({models[m]["family"] for m in labelings})
    if len(screener_families) < 2:
        flags.append(NOT_SCREENED)
    by_kind = labels_by_kind({m: r["claims"] for m, r in labelings.items()}, models)

    def found(kind: str) -> int:
        return sum(1 for label in by_kind[kind].values() if label["count_label"] is not None)

    # A kind of claim is carried forward when at least two families each found exactly one count of it.
    claims = [{"category": kind, "labels_by_family": by_kind[kind]} for kind in sorted(by_kind) if found(kind) >= 2]
    return {
        "file_sha256": case.file_sha256, "case_ref": case.case_ref, "decision_date": case.data["decision_date"],
        "claims": claims, "blinding_flags": flags, "screener_families": screener_families, "labeler_families": labeler_families,
        "counts_labelled_by_family": {models[m]["family"] + ":" + m: len(r["claims"]) for m, r in sorted(labelings.items())},
        "kinds_seen_but_not_registered": sorted(kind for kind in by_kind if found(kind) < 2),
        "formalize_prompt_sha256": sha256_bytes(build_formalize_prompt(case).encode("utf-8")), "notes": notes,
    }


NOT_SCREENED = "fewer than two vendor families gave a usable screening of the FACTS region"


def _is_role_record(run: dict[str, Any], cases: dict[str, LoadedCase]) -> bool:
    """A screener or labeler record for a known case, sent the prompt this kit builds for that role."""
    case = cases.get(run["case_id"])
    if case is None or run["role"] not in ("screen", "label"):
        return False
    return run["record"]["prompt"] == (build_screen_prompt(case) if run["role"] == "screen" else build_label_prompt(case))


# ----------------------------------------------------------------------------- registration


def frozen_code(paths: Paths) -> dict[str, str]:
    """Hash of every file under the code root, leaving out hidden files and folders, `__pycache__`
    folders, and the data folders and files (which are frozen separately)."""
    out: dict[str, str] = {}
    for folder, dirs, names in os.walk(paths.code_root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
        for name in sorted(names):
            path = Path(folder) / name
            rel = path.relative_to(paths.code_root).as_posix()
            if name.startswith(".") or rel in DATA_FILES or any(rel.startswith(d + "/") for d in DATA_DIRS):
                continue
            out[rel] = "symlink" if path.is_symlink() else sha256_file(path)
    return out


def _unfrozen_modules(paths: Paths, frozen: dict[str, str]) -> list[str]:
    """Repository code that is loaded right now but is not covered by the frozen hashes."""
    loose = []
    code_root = paths.code_root.resolve()
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if not file:
            continue
        try:
            rel = Path(file).resolve().relative_to(code_root).as_posix()
        except ValueError:
            continue
        if rel not in frozen:
            loose.append(rel)
    return sorted(loose)


def registration_digest(registration: dict[str, Any]) -> str:
    """Hash of everything in a registration except the hash itself. Post it somewhere public."""
    body = {k: v for k, v in registration.items() if k != "registration_sha256"}
    return sha256_bytes(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8", "surrogatepass"))


def freeze(paths: Paths, graph: RuleGraph, cases: dict[str, LoadedCase], models: dict[str, dict[str, Any]], buffer_days: int,
           runs: list[dict[str, Any]], files: dict[str, str], damaged: dict[str, str]) -> dict[str, Any]:
    """Everything a registration fixes, computed from what is on disk. `runs`, `files` and `damaged`
    are limited by the caller to the files that count as present at registration."""
    formalizers = sorted(m for m, meta in models.items() if meta["formalizer"])
    frozen_cases = {case_id: derive_case(case, runs, models) for case_id, case in sorted(cases.items())}
    return {
        "protocol_sha256": sha256_file(paths.protocol),
        "rule_graph_sha256": graph.graph_hash,
        "models_sha256": sha256_file(paths.models),
        "cutoff_buffer_days": buffer_days,
        "code_sha256": frozen_code(paths),
        "case_and_opinion_files": data_files(paths),
        "formalizers": formalizers,
        "cases": frozen_cases,
        "expected_runs": [[case_id, model] for case_id in sorted(frozen_cases) for model in formalizers],
        "run_files": dict(sorted(files.items())),
        "run_files_not_usable_records": dict(sorted(damaged.items())),
        # Anything in the runs folder at registration other than a screener or labeler record for a
        # known case, sent this kit's own prompt, means formalizing may already have been tried.
        "runs_other_than_screening_and_labelling": sorted(set(damaged) | {r["file"] for r in runs if not _is_role_record(r, cases)}),
    }


def data_files(paths: Paths) -> dict[str, str]:
    """Hash of every file under the cases and opinions folders, whether or not a case file refers to it."""
    out: dict[str, str] = {}
    for top in ("backtest/cases", "backtest/opinions"):
        base = paths.root / top
        for path in sorted(base.rglob("*")) if base.is_dir() else []:
            if path.is_dir() or path.name.startswith("."):
                continue
            out[path.relative_to(paths.root).as_posix()] = "symlink" if path.is_symlink() else sha256_file(path)
    return out


def _history_lines(paths: Paths) -> int:
    try:
        return sum(1 for line in paths.history.read_bytes().splitlines() if line.strip())
    except OSError:
        return 0


def register(paths: Paths | None = None, supersede: bool = False, graph: RuleGraph | None = None) -> dict[str, Any]:
    """Freeze the backtest.

    Refuses only when there is nothing sound to freeze (no valid case, a broken case file or model
    registry, no formalizer) or when a registration exists and `supersede` was not given. It never
    refuses because of what a run record says: unusable and repeated runs are frozen as they are
    and reported, so that nobody has to delete a record in order to register.
    """
    paths = paths or Paths()
    graph = graph or load_rule_graph()
    models, buffer_days, problems = load_models(paths.models)
    cases, case_problems = load_cases(paths)
    problems += case_problems
    if not cases:
        problems.append("no valid case files")
    if not any(meta["formalizer"] for meta in models.values()):
        problems.append("MODELS.json marks no model as a formalizer")
    dropped = [f for f in (_git(paths, "log", "--all", "--diff-filter=D", "--name-only", "--format=", "--",
                                 "backtest/runs", "backtest/registration.json") or "").splitlines()
               if f.strip() and not f.endswith("README.md")]
    if dropped:
        problems.append("this repository's history has had run records or a registration removed from it, so it can never report "
                        "REGISTERED. Start a new repository for each backtest (PROTOCOL.md, Order of work, step 0).")
    exists = paths.registration.exists()
    if exists and not supersede:
        problems.append("a registration already exists; use --supersede to replace it (the old one is kept and the generation number goes up; "
                        "the report says do-over only if records other than screening and labelling runs already exist)")
    if problems:
        raise ValueError("cannot register; fix these first:\n" + "\n".join(problems))

    runs, files, damaged = read_runs(paths)
    generation, supersedes = 1 + _history_lines(paths), None
    if exists:
        old_bytes = paths.registration.read_bytes()
        supersedes = sha256_bytes(old_bytes)
        with open(paths.history, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"superseded_file_sha256": supersedes, "registration_text": old_bytes.decode("utf-8", "replace")}) + "\n")
        generation += 1
    registration = {
        "generation": generation,
        "supersedes_file_sha256": supersedes,
        "registered_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        **freeze(paths, graph, cases, models, buffer_days, runs, files, damaged),
    }
    registration["registration_sha256"] = registration_digest(registration)
    scratch = paths.registration.with_name(".registration.json.writing")
    try:
        scratch.write_text(json.dumps(registration, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(scratch, paths.registration)
    finally:
        scratch.unlink(missing_ok=True)
    return registration


def _git(paths: Paths, *args: str) -> str | None:
    """Output of a git command run at the root, or None if git failed in any way. The caller's GIT_*
    environment is not passed on, so the answer comes from the checkout itself."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        proc = subprocess.run(["git", "--no-replace-objects", "-C", str(paths.root), *args], capture_output=True, text=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _tree(paths: Paths, commit: str, rels: list[str]) -> dict[str, tuple[str, str]] | None:
    """path -> (mode, blob) for the given paths in one commit."""
    listing = _git(paths, "ls-tree", "-r", "-z", commit, "--", *rels)
    if listing is None:
        return None
    tree = {}
    for entry in listing.split("\0"):
        if entry:
            meta, _, path = entry.partition("\t")
            mode, _kind, blob = meta.split(" ")
            tree[path] = (mode, blob)
    return tree


def git_findings(paths: Paths, generation: int, formalizer_files: list[str], frozen: list[str]) -> tuple[list[str], str | None]:
    """Reasons, from git, that a report cannot be called REGISTERED, and the commit that was read.

    - Everything the registration covers (`frozen`, the data files, the run records, the
      registration and its history) must be on disk exactly as committed at HEAD, whatever the index says.
    - No compiled Python may be committed: it would run in place of the frozen source.
    - Across every commit the checkout knows of (all branches, tags, stashes and the reflog, not
      only the current branch), each run record must have had one content and still have it, and
      the registration must have had no more versions than its generation.
    - On the current branch, the current registration must have been committed before each
      formalizer record that is scored.
    Any git failure counts as a finding.
    """
    runs_rel, reg_rel = "backtest/runs", "backtest/registration.json"
    top = _git(paths, "rev-parse", "--show-toplevel")
    if top is None:
        return ["not a usable git checkout: nothing shows whether records were deleted, replaced or rewritten"], None
    if Path(top.strip()).resolve() != paths.root.resolve():
        return ["the backtest is not at the top of its own git checkout"], None
    if (_git(paths, "rev-parse", "--is-shallow-repository") or "").strip() != "false":
        return ["a shallow clone: the history needed to check the records is missing"], None
    branch = (_git(paths, "rev-list", "HEAD") or "").split()
    known = (_git(paths, "rev-list", "--all", "--reflog", "HEAD") or "").split()
    listing = _git(paths, "ls-tree", "-r", "-z", "HEAD")
    if not branch or not known or listing is None:
        return ["git history could not be read"], None
    head_all = {}
    for entry in listing.split("\0"):
        if entry:
            meta, _, path = entry.partition("\t")
            head_all[path] = meta.split(" ")[2]
    reasons: list[str] = []

    compiled = sorted(p for p in head_all if p.endswith((".pyc", ".pyo")) or "__pycache__" in Path(p).parts)
    if compiled:
        reasons.append(f"compiled Python is committed and would run in place of the frozen source: {', '.join(compiled[:5])}")

    def visible(rel: str) -> bool:
        return not Path(rel).name.startswith(".") and not rel.endswith("/README.md")

    # What is on disk must be what is committed, byte for byte.
    covered = set(frozen) | set(data_files(paths))
    covered |= {p.relative_to(paths.root).as_posix() for p in paths.runs.rglob("*") if not p.is_dir() and not p.name.startswith(".")}
    covered |= {p.relative_to(paths.root).as_posix() for p in (paths.registration, paths.history, paths.models) if p.exists()}
    on_disk = sorted(covered)
    hashed = _git(paths, "hash-object", "--no-filters", "--", *on_disk) if on_disk else ""
    if hashed is None or len(hashed.split()) != len(on_disk):
        return reasons + ["git could not hash the working files"], branch[0]
    work = dict(zip(on_disk, hashed.split()))
    loose = sorted(p for p in work if head_all.get(p) != work[p])
    loose += sorted(p for p in head_all if p.startswith(runs_rel + "/") and visible(p) and p not in work)
    if loose:
        reasons.append("covered by the registration but not committed, or different from what is committed: "
                       f"{', '.join(loose[:5])}" + (" ..." if len(loose) > 5 else ""))

    trees: dict[str, dict[str, tuple[str, str]]] = {}
    for commit in known:
        tree = _tree(paths, commit, [runs_rel, reg_rel])
        if tree is None:
            return reasons + ["git history could not be read"], branch[0]
        trees[commit] = {p: v for p, v in tree.items() if visible(p)}
    head = trees[branch[0]]
    if any(mode not in ("100644", "100755") for mode, _ in head.values()):
        reasons.append("a run record or the registration is committed as a link, not a file")
    versions: dict[str, set[str]] = {}
    for tree in trees.values():
        for path, (_mode, blob) in tree.items():
            versions.setdefault(path, set()).add(blob)
    changed = sorted(p for p, blobs in versions.items() if p != reg_rel and (p not in head or blobs != {head[p][1]}))
    if changed:
        reasons.append("run records removed, replaced or rewritten at some point in the history this checkout knows of "
                       f"(any branch, stash or reflog entry): {', '.join(changed[:5])}" + (" ..." if len(changed) > 5 else ""))
    if len(versions.get(reg_rel, ())) > generation:
        reasons.append("history holds more versions of registration.json than its generation number: it was replaced or edited")

    # The current registration must have been committed, on this branch, before each scored formalizer record.
    if reg_rel in head:
        on_branch = [trees[c] for c in branch]
        late = [f for f in formalizer_files
                if not any(t.get(reg_rel, ("", ""))[1] == head[reg_rel][1] and f"{runs_rel}/{f}" not in t for t in on_branch)]
        if late:
            reasons.append(f"formalizer records committed together with the registration, not after it: {', '.join(sorted(late)[:5])}")
    return reasons, branch[0]


# ----------------------------------------------------------------------------- scoring


def court_class(label: dict[str, Any], category: str) -> tuple[str, str | None]:
    """How the court's ruling on a count is treated, and why if it is excluded."""
    if not label["confirmed"]:
        return "excluded", label["why_not"]
    disposition, ground = label["disposition"], label["ground"]
    if disposition == "survived":
        return "proceed", None
    if disposition in BY_SOURCE:
        return (disposition, None) if category == "fraud" else ("excluded", "the ruling does not fit the count's category")
    if disposition == "dismissed":
        if ground not in GROUND_TO_RULE:
            return "disposed_outside_coverage", None
        if GROUND_CATEGORY[ground] != category:
            return "excluded", "the ground does not fit the count's category"
        return "disposed_in_coverage", None
    return "excluded", "partial or other ruling"


def classify(court: str, ground: str | None, engine: dict[str, Any]) -> str:
    barred = engine["engine"] == "barred"
    if court == "proceed":
        return "false_bar" if barred else "true_pass"
    if court == "disposed_in_coverage":
        if not barred:
            return "missed_bar"
        return "true_bar" if GROUND_TO_RULE[ground] in engine["rules"] else "barred_on_other_ground"
    # The court dismissed for a reason the engine does not model. If the engine barred the claim it
    # reached the same result for a different reason, which is not agreement; it is reported apart.
    return "barred_where_court_used_unmodelled_ground" if barred else "outside_coverage"


def cutoff_group(decision_date: str, model: str, models: dict[str, dict[str, Any]], buffer_days: int) -> str:
    cutoff = models.get(model, {}).get("training_cutoff")
    if cutoff is None:
        return "cutoff_unknown"
    limit = datetime.date.fromisoformat(cutoff) + datetime.timedelta(days=buffer_days)
    return "post_cutoff" if datetime.date.fromisoformat(decision_date) > limit else "pre_cutoff"


def _tally(values: list[str]) -> dict[str, int]:
    return {v: values.count(v) for v in sorted(set(values))}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {name: sum(1 for r in rows if r["outcome"] == name) for name in OUTCOMES}
    fb, tp, tb = counts["false_bar"], counts["true_pass"], counts["true_bar"]
    missed = sum(counts[m] for m in MISSES)
    lost = [r for r in rows if r["outcome"] in UNUSABLE]
    lost_proceed = sum(1 for r in lost if r["court"] == "proceed")
    lost_disposed = sum(1 for r in lost if r["court"] == "disposed_in_coverage")
    scored = [r for r in rows if r["outcome"] in SCORED]
    survivors = [dict(r, survivor_note=str(r["survivor_note"])) for r in rows if r["outcome"] in ("false_bar", "true_pass")]
    argued = [r for r in survivors if r["survivor_note"] in ("bar_rejected", "bar_not_decided")]
    case_sets = {
        "proceed": {r["case_id"] for r in rows if r["outcome"] in ("false_bar", "true_pass")},
        "false": {r["case_id"] for r in rows if r["outcome"] == "false_bar"},
        "disposed": {r["case_id"] for r in rows if r["outcome"] in ("true_bar",) + MISSES},
        "missed": {r["case_id"] for r in rows if r["outcome"] in MISSES},
        "lost_proceed": {r["case_id"] for r in lost if r["court"] == "proceed"},
        "lost_disposed": {r["case_id"] for r in lost if r["court"] == "disposed_in_coverage"},
    }
    return {
        "counts": counts,
        "false_bar_rate": _rate(fb, fb + tp),
        "missed_bar_rate": _rate(missed, tb + missed),
        "false_bar_rate_if_unusable_runs_count_against": _rate(fb + lost_proceed, fb + tp + lost_proceed),
        "missed_bar_rate_if_unusable_runs_count_against": _rate(missed + lost_disposed, tb + missed + lost_disposed),
        # Most surviving counts offer the engine nothing to trip on. This is the rate over the
        # survivors where the court actually considered the bar.
        "false_bar_rate_where_the_bar_was_argued": _rate(sum(1 for r in argued if r["outcome"] == "false_bar"), len(argued)),
        "false_bar_rate_by_what_the_court_did_with_the_bar": {
            note: _rate(sum(1 for r in survivors if r["survivor_note"] == note and r["outcome"] == "false_bar"),
                        sum(1 for r in survivors if r["survivor_note"] == note))
            for note in sorted({str(r["survivor_note"]) for r in survivors})},
        "scored_rows_from_fraud_counts_decided_by_source": sum(1 for r in scored if r.get("part")),
        "cases_with_a_false_bar": _rate(len(case_sets["false"]), len(case_sets["proceed"])),
        "cases_with_a_missed_bar": _rate(len(case_sets["missed"]), len(case_sets["disposed"])),
        "cases_with_a_false_bar_if_unusable_runs_count_against": _rate(
            len(case_sets["false"] | case_sets["lost_proceed"]), len(case_sets["proceed"] | case_sets["lost_proceed"])),
        "cases_with_a_missed_bar_if_unusable_runs_count_against": _rate(
            len(case_sets["missed"] | case_sets["lost_disposed"]), len(case_sets["disposed"] | case_sets["lost_disposed"])),
        "engine_left_open": _rate(sum(1 for r in scored if r["engine"] == "open"), len(scored)),
        "questions_not_addressed": _rate(sum(r["questions_not_addressed"] for r in rows), sum(r["questions_asked"] for r in rows)),
        "answers_dropped_for_unbacked_quote": sum(r.get("answers_dropped_for_unbacked_quote", 0) for r in rows),
        "false_bars_by_known_gap": _tally([f for r in rows if r["outcome"] == "false_bar" for f in r["flags"]]),
        "missed_bars_by_known_gap": _tally([f for r in rows if r["outcome"] in MISSES for f in r["flags"]]),
        "excluded_by_reason": _tally([r["excluded_reason"] for r in rows if r["outcome"].startswith("excluded")]),
        "dismissed_on_unmodelled_ground": _tally([r["ground"] for r in rows if r["court"] == "disposed_outside_coverage"]),
        "distinct_cases_scored": len({r["case_id"] for r in scored}),
    }


def _unregistered(notes: list[str]) -> dict[str, Any]:
    return {"registration": "UNREGISTERED", "registration_notes": notes, "do_over": None, "by_model": {}, "cases": {}, "run_notes": [], "rows": []}


def score(paths: Paths | None = None, graph: RuleGraph | None = None) -> dict[str, Any]:
    """Compare the engine with the courts. Anything that stops the scorer finishing gives an
    UNREGISTERED report, never a traceback and never a partial result."""
    try:
        return _score(paths or Paths(), graph or load_rule_graph())
    except Exception as exc:
        return _unregistered([f"the scorer could not finish ({type(exc).__name__}: {str(exc)[:200]})"])


def _score(paths: Paths, graph: RuleGraph) -> dict[str, Any]:
    """Every number is recomputed from the case files and run records; the registration file is only
    compared against, never read for a value that is scored."""
    try:
        registration = json.loads(paths.registration.read_text(encoding="utf-8"))
        registered_at = datetime.datetime.fromisoformat(registration["registered_at_utc"])
        known = registration["run_files"]
        generation = registration["generation"]
        if registered_at.tzinfo is None or not isinstance(known, dict) or type(generation) is not int:
            raise ValueError("wrong form")
        digest_ok = registration.get("registration_sha256") == registration_digest(registration)
    except OSError:
        return _unregistered(["no registration file"])
    except Exception as exc:
        return _unregistered([f"the registration file is malformed ({type(exc).__name__})"])

    models, buffer_days, model_problems = load_models(paths.models)
    cases, case_problems = load_cases(paths)
    runs, files, damaged = read_runs(paths)
    reasons = list(model_problems) + list(case_problems)
    if not digest_ok:
        reasons.append("the registration file was edited after it was written")

    # Recompute the registration from the files that were present when it was made.
    try:
        body = freeze(paths, graph, cases, models, buffer_days, [r for r in runs if r["file"] in known],
                      {n: h for n, h in files.items() if n in known}, {n: w for n, w in damaged.items() if n in known})
    except OSError as exc:
        return _unregistered(reasons + [f"a frozen file cannot be read ({type(exc).__name__})"])
    for key, value in body.items():
        if registration.get(key) == value:
            continue
        if key == "cases" and isinstance(registration.get(key), dict):
            changed = sorted(c for c in set(value) | set(registration[key]) if registration[key].get(c) != value.get(c))
            reasons.append(f"what was registered for {', '.join(changed[:5])} does not follow from the case files and the screener and labeler runs")
        elif key in ("code_sha256", "case_and_opinion_files") and isinstance(registration.get(key), dict):
            changed = sorted(f for f in set(value) | set(registration[key]) if registration[key].get(f) != value.get(f))
            reasons.append(f"frozen files changed since registration: {', '.join(changed[:5])}")
        else:
            reasons.append(f"{key} changed since registration")
    loose = _unfrozen_modules(paths, body["code_sha256"])
    if loose:
        reasons.append(f"repository code is loaded that registration does not cover: {', '.join(loose[:5])}")
    if generation != 1 + _history_lines(paths):
        reasons.append("the generation number does not match the history of superseded registrations")
    new_damaged = sorted(n for n in damaged if n not in known)
    if new_damaged:
        reasons.append(f"files added to the runs folder since registration are not intact run records: {', '.join(new_damaged[:5])}")

    expected = {(c, m) for c, m in body["expected_runs"]}
    chosen: dict[tuple[str, str], dict[str, Any]] = {}
    run_notes: list[str] = []
    for run in runs:
        if run["file"] in known:
            continue
        key = (run["case_id"], run["model"])
        if run["when"] <= registered_at:
            # Either the clock was wrong or the registration was rewritten to leave this record out.
            reasons.append(f"{run['file']}: a record that is not in the registration is stamped before it")
        elif run["role"] != "formalize":
            run_notes.append(f"{run['file']}: a {run['role']} run made after registration; not used")
        elif key not in expected:
            run_notes.append(f"{run['file']}: not an expected formalizer run; not scored")
        elif key in chosen:
            run_notes.append(f"{run['file']}: a later run of {run['model']} on {run['case_id']}; only the first is scored")
        else:
            chosen[key] = run

    rows: list[dict[str, Any]] = []
    for case_id, model in sorted(expected):
        frozen, case = body["cases"][case_id], cases[case_id]
        family = models[model]["family"]
        group = cutoff_group(frozen["decision_date"], model, models, buffer_days)
        run = chosen.get((case_id, model))
        invalid: list[str] = []
        answers_by_kind: dict[str, Any] = {}
        if run is not None:
            invalid = _run_usable(run, build_formalize_prompt(case), True, models)
            if not invalid:
                response, invalid = parse_json_response(run["record"]["response"])
            if not invalid:
                invalid, answers_by_kind, dropped = validate_formalization(case, response)
                run_notes += [f"{run['file']}: {d}" for d in dropped]
        for claim in frozen["claims"]:
            label = label_consensus(claim["labels_by_family"], exclude_family=family)
            court, why = court_class(label, claim["category"])
            base = {"case_id": case_id, "claim": claim["category"], "part": None, "category": claim["category"], "model": model,
                    "count_labels": {f: lab["count_label"] for f, lab in claim["labels_by_family"].items() if lab["count_label"]},
                    "cutoff_group": group, "court": court, "disposition": label["disposition"], "ground": label["ground"],
                    "survivor_note": label["survivor_note"], "label_families": label["families"], "excluded_reason": None,
                    "run_record": run["file"] if run else None, "engine": None, "engine_rules": [], "flags": [], "note": "",
                    "questions_asked": 0, "questions_not_addressed": 0, "answers_dropped_for_unbacked_quote": 0}
            if frozen["blinding_flags"]:
                only_unscreened = frozen["blinding_flags"] == [NOT_SCREENED]
                rows.append({**base, "outcome": "excluded_blinding", "excluded_reason":
                             "not screened by two vendor families" if only_unscreened else "the FACTS region may reveal the ruling"})
                continue
            if court == "excluded":
                rows.append({**base, "outcome": "excluded_label", "excluded_reason": why})
                continue
            # A fraud count the court split by source is two scored parts: the part resting on
            # statements outside the contract (dismissed) and the part resting on the contract's
            # own representations (survived).
            # (A count dismissed in full, but for a different reason on its contract part, is the same
            # with the second part outside coverage.) The outside-the-contract part is evaluated as
            # fraud resting only on outside statements: the scorer, not the formalizer, supplies that.
            outside = ("outside_contract", "disposed_in_coverage", "anti_reliance", None)
            parts = {"split_by_source": [outside, ("contract_representations", "proceed", None, "split_contract_part")],
                     "dismissed_by_source": [outside, ("contract_representations", "disposed_outside_coverage", "other_ground", None)],
                     }.get(court, [(None, court, label["ground"], label["survivor_note"])])
            for index, (part, part_court, part_ground, note) in enumerate(parts):
                row = {**base, "part": part, "court": part_court, "ground": part_ground, "survivor_note": note}
                if run is None:
                    rows.append({**row, "outcome": "run_missing"})
                elif invalid:
                    rows.append({**row, "outcome": "formalization_invalid", "note": "; ".join(invalid)[:400]})
                else:
                    answers = answers_by_kind[claim["category"]]
                    result = engine_result(f"{case_id}:{claim['category']}", claim["category"], answers, graph, paths.code_root,
                                           part="outside_contract" if part == "outside_contract" else None)
                    rows.append({**row, "engine": result["engine"], "engine_rules": result["rules"], "flags": result["flags"],
                                 "note": result["note"], "outcome": classify(part_court, part_ground, result),
                                 "questions_asked": len(answers) if index == 0 else 0,
                                 "questions_not_addressed": sum(1 for a in answers.values() if a["answer"] == "not_addressed") if index == 0 else 0,
                                 "answers_dropped_for_unbacked_quote": sum(1 for a in answers.values() if a.get("dropped")) if index == 0 else 0})

    git_reasons, git_head = git_findings(paths, generation, sorted(r["file"] for r in chosen.values()), sorted(body["code_sha256"]))
    reasons += git_reasons
    by_model = {model: {group: summarize([r for r in rows if r["model"] == model and r["cutoff_group"] == group])
                        for group in ("post_cutoff", "pre_cutoff", "cutoff_unknown")} for model in body["formalizers"]}
    prior = body["runs_other_than_screening_and_labelling"]
    case_report = {case_id: {k: frozen[k] for k in ("decision_date", "blinding_flags", "screener_families", "labeler_families",
                                                     "counts_labelled_by_family", "kinds_seen_but_not_registered", "notes")}
                   | {"claims_registered": len(frozen["claims"])} for case_id, frozen in body["cases"].items()}
    return {
        "registration": "REGISTERED" if not reasons else "UNREGISTERED",
        "registration_notes": reasons,
        "registration_sha256": registration.get("registration_sha256"),
        "registration_generation": generation,
        "git_commit_read": git_head,
        # A do-over is formalizing again after formalizing was tried. Re-registering before any
        # formalizer run (to fix the model list, say) is not one; the generation number still shows it.
        "do_over": bool(prior),
        "runs_other_than_screening_and_labelling_present_at_registration": prior,
        "registered_at_utc": registration["registered_at_utc"],
        "headline": ("by_model[<model>]['post_cutoff']: false_bar_rate and missed_bar_rate, read together, never pooled "
                     "across models, beside the rates that count unusable runs against the engine. pre_cutoff and "
                     "cutoff_unknown results may reflect the model remembering the case."),
        "by_model": by_model,
        "cases": case_report,
        "claims_needed_for_a_5pct_upper_bound_with_zero_errors": claims_needed_for_upper_bound(0.05),
        "screening_and_labelling_records_not_used": {case_id: [n for n in frozen["notes"] if "NOT USED" in n]
                                                     for case_id, frozen in body["cases"].items() if any("NOT USED" in n for n in frozen["notes"])},
        "run_notes": run_notes,
        "rows": rows,
    }


def _fmt(rate: dict[str, Any]) -> str:
    lo, hi = math.floor(rate["ci95"][0] * 100) / 100, math.ceil(rate["ci95"][1] * 100) / 100
    return f"{rate['k']}/{rate['n']} (95% interval {lo:.2f} to {hi:.2f})"


def run_role(paths: Paths, role: str, case_id: str, model_label: str) -> tuple[int, str]:
    """Make one recorded run the way the scorer expects: the kit's own prompt, the command listed for
    the model, the right purpose, and the model's listed tool access. Returns (exit code, message)."""
    cases, problems = load_cases(paths)
    models, _, model_problems = load_models(paths.models)
    case, model = cases.get(case_id), normalize_name(model_label)
    if case is None or model not in models:
        return 1, "\n".join(problems + model_problems) or f"no valid case {case_id!r} or no model {model_label!r} in MODELS.json"
    meta = {"tools": models[model]["tools"]} if models[model]["tools"] else {}
    if role in ("screen", "formalize") and meta.get("tools") != "none":
        return 1, f"{model_label} is not listed with \"tools\": \"none\" in MODELS.json; a {role} run must be made without tools"
    runs, _, _ = read_runs(paths)
    known: dict[str, Any] = {}
    if role == "formalize":
        try:
            known = json.loads(paths.registration.read_text(encoding="utf-8"))["run_files"]
            assert isinstance(known, dict)
        except Exception:
            return 1, "register first: formalizer runs come after registration"
        prompt = build_formalize_prompt(case)
    else:
        prompt = build_screen_prompt(case) if role == "screen" else build_label_prompt(case)
    earlier = [r for r in runs if r["role"] == role and r["case_id"] == case_id and r["model"] == model
               and not (role == "formalize" and r["file"] in known)]  # formalizer runs from before this registration do not count
    if earlier:
        return 1, f"{model_label} already has a {role} run for {case_id}; only the first counts, so a second is not made"
    path = run_model(prompt, model, models[model]["command"], paths.runs, purpose=f"{role}:{case_id}", meta=meta)
    record = json.loads(path.read_text(encoding="utf-8"))
    state = "the command succeeded" if record.get("ok") else "THE COMMAND FAILED, and this still counts as the model's one run"
    return 0, f"recorded {path.name}: {state}. Commit and push it now."


def try_model(paths: Paths, model_label: str) -> tuple[int, str]:
    """Send a throwaway prompt to a model's listed command, to see that the command works. Nothing is recorded."""
    models, _, problems = load_models(paths.models)
    model = normalize_name(model_label)
    if model not in models:
        return 1, "\n".join(problems) or f"no model {model_label!r} in MODELS.json"
    try:
        proc = subprocess.run(models[model]["command"], input="Reply with the single word READY.", capture_output=True, text=True,
                              errors="replace", timeout=300)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return 1, f"the command could not be run: {type(exc).__name__}: {exc}"
    return (0 if proc.returncode == 0 else 1), f"exit code {proc.returncode}; it printed: {proc.stdout.strip()[:300]!r} {proc.stderr.strip()[-300:]}"


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return _main(argv)
    except Exception as exc:  # a clear line, not a traceback
        print(f"stopped: {type(exc).__name__}: {str(exc)[:300]}", file=sys.stderr)
        return 1


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("prompt", "run"):
        cmd = sub.add_parser(name)
        cmd.add_argument("role", choices=ROLES_OF_RUN)
        cmd.add_argument("case_id")
        if name == "run":
            cmd.add_argument("model")
    sub.add_parser("check")
    sub.add_parser("try").add_argument("model")
    reg = sub.add_parser("register")
    reg.add_argument("--supersede", action="store_true")
    sc = sub.add_parser("score")
    sc.add_argument("--out", default=None)
    sc.add_argument("--data", default=None, help="score someone else's repository with THIS copy of the kit: the path of their clone")
    args = parser.parse_args(argv)
    paths = Paths()
    if getattr(args, "data", None):
        # An outsider's check: the code and rules are this copy's own, and only the records, case
        # files and git history are read from the other repository. Nothing in it is imported or run.
        paths = Paths(root=Path(args.data).resolve(), code_root=ROOT)

    if args.action == "check":
        cases, problems = load_cases(paths)
        models, _, model_problems = load_models(paths.models)
        print(f"{len(cases)} valid case file(s), {len(models)} model(s) listed")
        for case in cases.values():
            for flag in case.blinding_flags:
                print(f"  {case.case_id}: will be excluded: {flag}")
        for line in problems + model_problems:
            print(line)
        return 1 if problems or model_problems else 0
    if args.action == "try":
        code, message = try_model(paths, args.model)
        print(message)
        return code
    if args.action == "run":
        code, message = run_role(paths, args.role, args.case_id, args.model)
        print(message, file=sys.stderr if code else sys.stdout)
        return code
    if args.action == "prompt":
        cases, problems = load_cases(paths)
        case = cases.get(args.case_id)
        if case is None:
            print("\n".join(problems) or f"no valid case {args.case_id!r}", file=sys.stderr)
            return 1
        if args.role == "screen":
            sys.stdout.write(build_screen_prompt(case))
        elif args.role == "label":
            sys.stdout.write(build_label_prompt(case))
        else:
            if not paths.registration.is_file():
                print("register first: formalizer runs come after registration", file=sys.stderr)
                return 1
            sys.stdout.write(build_formalize_prompt(case))
        return 0
    if args.action == "register":
        try:
            doc = register(paths, supersede=args.supersede)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"registered generation {doc['generation']}: {len(doc['cases'])} cases, "
              f"{sum(len(c['claims']) for c in doc['cases'].values())} claims, {len(doc['expected_runs'])} formalizer runs expected")
        for case_id, entry in doc["cases"].items():
            for line in entry["blinding_flags"] + entry["notes"] + ([] if entry["claims"] else ["no claim to score"]):
                print(f"  {case_id}: {line}")
        if doc["runs_other_than_screening_and_labelling"]:
            print("  NOTE: the runs folder already holds records other than this kit's screening and labelling runs; reports will say do_over")
        print(f"registration_sha256 {doc['registration_sha256']}\nCommit and push backtest/registration.json"
              + (" and backtest/registration_history.jsonl" if doc["generation"] > 1 else "")
              + " now, on their own, and post that hash publicly, before any formalizer run.")
        return 0
    report = score(paths)
    out = Path(args.out) if args.out else (Path.cwd() / "REPORT.json" if args.data else paths.root / "backtest" / "REPORT.json")
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{report['registration']} (a self-check; see PROTOCOL.md); commit read: {report.get('git_commit_read')}; report at {out}")
    print(f"  registration_sha256 {report.get('registration_sha256')}")
    for note in report["registration_notes"]:
        print(f"  not registered: {note}")
    if report.get("do_over"):
        print("  DO-OVER: formalizing was tried before this registration")
    unused = sum(len(v) for v in report.get("screening_and_labelling_records_not_used", {}).values())
    if unused:
        print(f"  {unused} screening or labelling record(s) present at registration were not used; see the report")
    for model, groups in report["by_model"].items():
        for group, title in (("post_cutoff", "opinions after its training cutoff (the headline)"),
                             ("pre_cutoff", "opinions it may have seen in training"), ("cutoff_unknown", "no listed training cutoff: not a headline")):
            s = groups[group]
            if not any(s["counts"].values()):
                continue
            print(f"  {model}, {title}:")
            print(f"    false bars {_fmt(s['false_bar_rate'])}; counting unusable runs against: {_fmt(s['false_bar_rate_if_unusable_runs_count_against'])}")
            print(f"    missed bars {_fmt(s['missed_bar_rate'])}; counting unusable runs against: {_fmt(s['missed_bar_rate_if_unusable_runs_count_against'])}")
    return 0 if report["registration"] == "REGISTERED" else 2


if __name__ == "__main__":
    sys.exit(main())
