"""FrameGraph rule-graph engine.

One engine, two views of every claim:

* The *compat* view reproduces the refusal reasons of the original hand-coded pruner exactly, so
  frozen benchmark results replay unchanged.
* The *graph* view is what the design is for. Each claim gets one of five statuses

      BARRED        a sourced rule of law or a contract term disposes of the claim
      UNSUPPORTED   the claim as submitted is not made out (missing element, bad citation, ...)
      OPEN          the outcome turns on something not established: a disputed fact, a bar whose
                    applicability condition is not in the record, or a contested defeater
      STANDING      nothing encoded disposes of it
      NOT_ASSESSED  the rule graph has no coverage for this claim type, so silence means nothing

  together with the ordered derivation that produced it. No numeric weight is typed in anywhere
  in this view: uncertainty is carried as OPEN questions, not as basis points.

Legal rules live in `rules/LEGAL_RULES.json`. A bar names the conditions under which it applies and
the rules that defeat it; every rule cites a hash-pinned majority holding in `cases/CASES.json`.
`rules/COVERAGE.json` records what the graph has been taught, `cases/AUTHORITY.json` records court
level and whether anyone has checked later treatment, and `cases/ATTESTATIONS.json` records who has
confirmed that an encoded proposition actually follows from its quote.

This module must not import `mechanism.claim_pruner` (which imports it).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from typing import Any

from shared.schema import (
    VALID_CLAIM_TYPES,
    VALID_FACT_STATUSES,
    CapTableAndDisputeContext,
    ClausePacket,
    PrecedentEntry,
    TypedClaim,
)

ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT / "rules" / "LEGAL_RULES.json"
COVERAGE_PATH = ROOT / "rules" / "COVERAGE.json"
CASES_PATH = ROOT / "cases" / "CASES.json"
AUTHORITY_PATH = ROOT / "cases" / "AUTHORITY.json"
ATTESTATIONS_PATH = ROOT / "cases" / "ATTESTATIONS.json"

BARRED = "BARRED"
UNSUPPORTED = "UNSUPPORTED"
OPEN = "OPEN"
STANDING = "STANDING"
NOT_ASSESSED = "NOT_ASSESSED"
GRAPH_STATUSES = (BARRED, UNSUPPORTED, OPEN, STANDING, NOT_ASSESSED)

RULE_KINDS = frozenset({"bar", "defeater", "preserve", "necessary_elements"})
OVERCOME_CONDITIONS = frozenset(
    {"cure_precondition_met", "holding_elements_established", "holding_cited_as_controlling"}
)
ESTABLISHED = frozenset({"verified_exhibit", "stipulated"})

_PROPOSITION_FIELDS = (
    "entry_id",
    "verbatim_quote",
    "voice",
    "relation_strength",
    "doctrinal_topic",
    "required_elements",
    "bars_claim_types",
)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def proposition_sha256(entry: dict[str, Any]) -> str:
    """Hash of what an entry *claims* its quote means. An attestation is tied to this hash."""
    return _sha256_text(_canonical({k: entry.get(k) for k in _PROPOSITION_FIELDS}))


def _manifest_record(source_file: str, root: Path) -> dict[str, Any] | None:
    manifest = root / "cases" / "SOURCES" / "MANIFEST.json"
    if not manifest.is_file():
        return None
    try:
        files = json.loads(manifest.read_text(encoding="utf-8")).get("files", [])
    except ValueError:
        return None
    return next((f for f in files if f.get("source_file") == source_file), None)


def verify_precedent_pin(entry: dict[str, Any], root: Path = ROOT) -> str:
    """Check an entry against its saved opinion: 'verified', 'failed' or 'source_missing'.

    'verified' means the saved file hashes to `source_sha256` and the quote occurs (whitespace
    collapsed) in an opinion of the right voice: a dissenting opinion for a `dissent` entry, a
    non-dissenting one otherwise. For a PDF source the quote is read from its extracted-text
    sidecar, and the sidecar must itself hash to the value recorded for it in
    `cases/SOURCES/MANIFEST.json`; an unrecorded or altered sidecar fails.
    """
    source_file = str(entry.get("source_file", ""))
    path = root / source_file
    if not source_file or not path.is_file():
        return "source_missing"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry.get("source_sha256"):
        return "failed"
    quote = _collapse(str(entry.get("verbatim_quote", "")))
    if not quote:
        return "failed"
    if path.suffix == ".json":
        try:
            opinions = json.loads(raw)["casebody"]["opinions"]
        except (ValueError, KeyError, TypeError):
            return "failed"
        want_dissent = entry.get("voice") == "dissent"
        texts = [o.get("text", "") for o in opinions if (o.get("type") == "dissent") == want_dissent]
        return "verified" if any(quote in _collapse(t) for t in texts) else "failed"
    record = _manifest_record(source_file, root)
    if record is None or not record.get("text_sidecar") or not record.get("text_sidecar_sha256"):
        return "source_missing"
    sidecar = root / str(record["text_sidecar"])
    if not sidecar.is_file():
        return "source_missing"
    sidecar_raw = sidecar.read_bytes()
    if hashlib.sha256(sidecar_raw).hexdigest() != record["text_sidecar_sha256"]:
        return "failed"
    return "verified" if quote in _collapse(sidecar_raw.decode("utf-8", errors="ignore")) else "failed"


@dataclass(frozen=True)
class Rule:
    rule_id: str
    kind: str  # RULE_KINDS
    target_claim_type: str
    cited_precedent_id: str
    trigger_contract_flag: str | None = None
    applicability: tuple[dict[str, Any], ...] = ()
    defeated_by: tuple[str, ...] = ()
    when_elements_established: tuple[str, ...] = ()
    legacy_reason_tag: str | None = None
    # For a necessary_elements rule: the named contract check that decides it in the graph view.
    satisfied_by_contract_check: str | None = None
    # For a necessary_elements rule: which of the cited entry's elements are facts to be shown.
    # Empty means all of them. Lets a rule leave out an element that is not a fact (a burden).
    necessary_fact_elements: tuple[str, ...] = ()
    rationale: str = ""
    review_status: str = "unreviewed"


@dataclass(frozen=True)
class EvaluationPolicy:
    """Optional strictness switches for the graph view. Defaults change nothing."""

    # Report a bar that rests only on trial-court (persuasive) authority as OPEN instead of BARRED.
    treat_persuasive_only_bars_as_open: bool = False
    # Report a bar whose cited proposition nobody has attested as OPEN instead of BARRED.
    require_attested_interpretations: bool = False


@dataclass
class RuleGraph:
    rules: tuple[Rule, ...]
    holding_bar_policy: dict[str, dict[str, Any]]
    coverage: dict[str, dict[str, Any]]
    cases: dict[str, dict[str, Any]]
    authority: dict[str, dict[str, Any]]
    attestations: list[dict[str, Any]]
    pin_status: dict[str, str]
    graph_hash: str
    # Claim types that must cite at least one controlling holding (from the rules file).
    holding_required_claim_types: frozenset[str] = frozenset()
    rules_by_id: dict[str, Rule] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rules_by_id = {r.rule_id: r for r in self.rules}

    def rule_for_precedent(self, precedent_id: str, claim_type: str) -> Rule | None:
        for r in self.rules:
            if r.cited_precedent_id == precedent_id and r.target_claim_type == claim_type:
                if r.kind in ("bar", "necessary_elements"):
                    return r
        return None

    def necessary_elements(self, rule: Rule) -> list[str]:
        """The facts a necessary_elements rule requires in the graph view."""
        if rule.necessary_fact_elements:
            return list(rule.necessary_fact_elements)
        return list(self.cases[rule.cited_precedent_id].get("required_elements") or [])

    def coverage_for(self, claim_type: str) -> dict[str, Any]:
        declared = self.coverage.get(claim_type)
        rule_ids = [r.rule_id for r in self.rules if r.target_claim_type == claim_type]
        if declared is None:
            return {"level": "none", "rule_ids": rule_ids}
        return {"level": str(declared.get("level", "none")), "rule_ids": rule_ids}

    def attestation_status(self, precedent_id: str) -> str:
        """'attested', 'disputed' or 'unattested' for an entry's current proposition."""
        entry = self.cases.get(precedent_id)
        if entry is None:
            return "unattested"
        current = proposition_sha256(entry)
        mine = [
            a
            for a in self.attestations
            if a.get("entry_id") == precedent_id and a.get("proposition_sha256") == current
        ]
        if any(a.get("verdict") == "does_not_support" for a in mine):
            return "disputed"
        supports = [a for a in mine if a.get("verdict") == "supports"]
        lawyers = {a.get("attestor") for a in supports if a.get("attestor_kind") == "lawyer"}
        models = {a.get("attestor") for a in supports if a.get("attestor_kind") == "model"}
        if lawyers or len(models) >= 2:
            return "attested"
        return "unattested"

    def source_pin(self, precedent_id: str, fallback: PrecedentEntry | None = None) -> dict[str, Any]:
        """The pinned source for a precedent. `fallback` is the entry the caller supplied: when it
        is absent from the corpus, or differs from the corpus entry of the same id, the pin says so
        and is never 'verified'."""
        entry = self.cases.get(precedent_id)
        differs = entry is not None and fallback is not None and not _same_proposition(fallback, entry)
        if entry is None or differs:
            pin: dict[str, Any] = {
                "type": "precedent",
                "entry_id": precedent_id,
                "pin_status": "differs_from_corpus" if differs else "not_in_corpus",
            }
            if fallback is not None:
                pin.update(
                    case_name=fallback.case_name,
                    citation=fallback.citation,
                    court=fallback.court,
                    voice=fallback.voice,
                    source_sha256=fallback.source_sha256,
                    verbatim_quote=fallback.verbatim_quote,
                )
            return pin
        auth = self.authority.get(precedent_id, {})
        return {
            "type": "precedent",
            "entry_id": precedent_id,
            "case_name": entry["case_name"],
            "citation": entry["citation"],
            "court": entry["court"],
            "voice": entry["voice"],
            "source_sha256": entry["source_sha256"],
            "verbatim_quote": entry["verbatim_quote"],
            "pin_status": self.pin_status.get(precedent_id, "source_missing"),
            "precedential_weight": auth.get("precedential_weight", "unknown"),
            "subsequent_treatment": (auth.get("subsequent_treatment") or {}).get("status", "unverified"),
            "interpretation": self.attestation_status(precedent_id),
        }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_rule(raw: dict[str, Any]) -> Rule:
    return Rule(
        rule_id=str(raw["rule_id"]),
        kind=str(raw["kind"]),
        target_claim_type=str(raw["target_claim_type"]),
        cited_precedent_id=str(raw["cited_precedent_id"]),
        trigger_contract_flag=raw.get("trigger_contract_flag"),
        applicability=tuple(dict(a) for a in raw.get("applicability", [])),
        defeated_by=tuple(str(d) for d in raw.get("defeated_by", [])),
        when_elements_established=tuple(str(e) for e in raw.get("when_elements_established", [])),
        legacy_reason_tag=raw.get("legacy_reason_tag"),
        satisfied_by_contract_check=raw.get("satisfied_by_contract_check"),
        necessary_fact_elements=tuple(str(e) for e in raw.get("necessary_fact_elements", [])),
        rationale=str(raw.get("rationale", "")),
        review_status=str(raw.get("review_status", "unreviewed")),
    )


_GRAPH_CACHE: dict[tuple, RuleGraph] = {}


def load_rule_graph(
    rules_path: Path = RULES_PATH,
    coverage_path: Path = COVERAGE_PATH,
    cases_path: Path = CASES_PATH,
    authority_path: Path = AUTHORITY_PATH,
    attestations_path: Path = ATTESTATIONS_PATH,
    root: Path = ROOT,
) -> RuleGraph:
    """Load and validate the rule graph. Fails closed: a rule that cites an unknown entry, a
    non-holding, or an entry whose pin does not verify raises `ValueError`."""
    paths = (rules_path, coverage_path, cases_path, authority_path, attestations_path)
    cases_doc = _read_json(cases_path)
    sources_dir = root / "cases" / "SOURCES"
    source_files = sorted(sources_dir.iterdir()) if sources_dir.is_dir() else []

    def stamp(path: Path) -> tuple[str, int | None, int | None]:
        if not path.is_file():
            return (str(path), None, None)
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)

    key = tuple(stamp(p) for p in paths) + tuple(stamp(p) for p in source_files) + (str(root),)
    cached = _GRAPH_CACHE.get(key)
    if cached is not None:
        return cached

    rules_doc = _read_json(rules_path)
    coverage_doc = _read_json(coverage_path) if coverage_path.is_file() else {"claim_types": {}}
    authority_doc = _read_json(authority_path) if authority_path.is_file() else {"entries": {}}
    attest_doc = _read_json(attestations_path) if attestations_path.is_file() else {"attestations": []}

    cases = {e["entry_id"]: e for e in cases_doc["entries"]}
    pin_status = {eid: verify_precedent_pin(e, root) for eid, e in cases.items()}
    rules = tuple(_build_rule(r) for r in rules_doc["rules"])

    seen: set[str] = set()
    by_id = {r.rule_id: r for r in rules}
    for r in rules:
        if r.rule_id in seen:
            raise ValueError(f"Duplicate rule id {r.rule_id!r}")
        seen.add(r.rule_id)
        if r.kind not in RULE_KINDS:
            raise ValueError(f"Rule {r.rule_id} has unknown kind {r.kind!r}")
        if r.target_claim_type not in VALID_CLAIM_TYPES:
            raise ValueError(f"Rule {r.rule_id} targets unknown claim type {r.target_claim_type!r}")
        entry = cases.get(r.cited_precedent_id)
        if entry is None:
            raise ValueError(f"Rule {r.rule_id} cites unpinned precedent {r.cited_precedent_id!r} not in CASES.json")
        if entry.get("voice") != "holding" or entry.get("relation_strength") == "not_decided":
            raise ValueError(f"Rule {r.rule_id} cites a non-holding ({entry.get('voice')!r})")
        if len(str(entry.get("source_sha256", ""))) != 64:
            raise ValueError(f"Rule {r.rule_id} precedent {r.cited_precedent_id!r} lacks 64-hex source_sha256")
        if pin_status[r.cited_precedent_id] != "verified":
            raise ValueError(
                f"Rule {r.rule_id} cites {r.cited_precedent_id!r} whose pin is "
                f"{pin_status[r.cited_precedent_id]!r}: the saved opinion is missing or its hash or quote does not verify"
            )
        if r.kind == "bar":
            if not r.trigger_contract_flag:
                raise ValueError(f"Bar {r.rule_id} needs trigger_contract_flag")
            if not r.legacy_reason_tag:
                raise ValueError(f"Bar {r.rule_id} needs legacy_reason_tag")
            for a in r.applicability:
                if a.get("established_by") not in ("contract_flag", "claim_type", "premise"):
                    raise ValueError(f"Bar {r.rule_id} has unknown applicability source {a!r}")
                if a.get("established_by") == "contract_flag" and not a.get("flag"):
                    raise ValueError(f"Bar {r.rule_id} applicability {a!r} needs a flag")
            for did in r.defeated_by:
                d = by_id.get(did)
                if d is None or d.kind != "defeater" or d.target_claim_type != r.target_claim_type:
                    raise ValueError(f"Bar {r.rule_id} names invalid defeater {did!r}")
        if r.kind == "defeater" and not r.when_elements_established:
            raise ValueError(f"Defeater {r.rule_id} needs when_elements_established")
        if r.necessary_fact_elements:
            if r.kind != "necessary_elements" or not set(r.necessary_fact_elements) <= set(entry.get("required_elements") or []):
                raise ValueError(f"Rule {r.rule_id} lists necessary_fact_elements that its cited entry does not have")
        if r.satisfied_by_contract_check is not None:
            if r.kind != "necessary_elements" or r.satisfied_by_contract_check not in ("cure_precondition_met",):
                raise ValueError(f"Rule {r.rule_id} has an invalid satisfied_by_contract_check")

    policy = {k: v for k, v in rules_doc.get("holding_bar_policy", {}).items() if k != "description"}
    for claim_type, pol in policy.items():
        if claim_type not in VALID_CLAIM_TYPES:
            raise ValueError(f"holding_bar_policy names unknown claim type {claim_type!r}")
        for cond in pol.get("overcome_when", []):
            if cond not in OVERCOME_CONDITIONS:
                raise ValueError(f"holding_bar_policy[{claim_type}] has unknown condition {cond!r}")

    if "claim_types_requiring_controlling_holding" not in rules_doc:
        raise ValueError("Rules file must list claim_types_requiring_controlling_holding")
    holding_required = frozenset(str(c) for c in rules_doc["claim_types_requiring_controlling_holding"])
    if not holding_required <= VALID_CLAIM_TYPES:
        raise ValueError("claim_types_requiring_controlling_holding names an unknown claim type")

    coverage = dict(coverage_doc.get("claim_types", {}))
    authority = dict(authority_doc.get("entries", {}))
    for eid, meta in authority.items():
        entry = cases.get(eid)
        if entry is None:
            continue
        is_holding = entry.get("voice") == "holding" and entry.get("relation_strength") != "not_decided"
        if not is_holding and meta.get("precedential_weight") != "none_not_a_holding":
            raise ValueError(f"AUTHORITY.json gives weight to {eid!r}, which is not a holding")
    manifest_path = sources_dir / "MANIFEST.json"
    manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest() if manifest_path.is_file() else None
    attestations = list(attest_doc.get("attestations", []))
    graph_hash = _sha256_text(
        _canonical(
            {
                "rules": rules_doc.get("rules"),
                "holding_bar_policy": policy,
                "holding_required": sorted(holding_required),
                "pin_status": pin_status,
                "manifest_sha256": manifest_sha,
                "coverage": coverage,
                "cases": cases_doc["entries"],
                "authority": authority,
                "attestations": attestations,
            }
        )
    )
    graph = RuleGraph(
        rules=rules,
        holding_bar_policy=policy,
        coverage=coverage,
        cases=cases,
        authority=authority,
        attestations=attestations,
        pin_status=pin_status,
        graph_hash=graph_hash,
        holding_required_claim_types=holding_required,
    )
    _GRAPH_CACHE[key] = graph
    return graph


@dataclass
class Analysis:
    """Everything the engine concluded about one claim, in both views."""

    claim_id: str
    claim_type: str
    compat_reasons: list[str]
    controlling_holdings: list[str]
    rejected_non_holdings: list[str]
    has_disputed: bool
    adverse_shift_bps: int
    status: str
    open_questions: list[dict[str, Any]]
    coverage: dict[str, Any]
    steps: list[dict[str, Any]]
    graph_hash: str
    # Hash of everything the evaluation was given, so a record is tied to its inputs.
    inputs_sha256: str = ""


def _fold_status(steps: list[dict[str, Any]], coverage_level: str) -> str:
    effects = {s.get("effect") for s in steps}
    if "bars" in effects:
        return BARRED
    if "unsupported" in effects:
        return UNSUPPORTED
    status = OPEN if "open" in effects else STANDING
    if coverage_level == "none":
        return NOT_ASSESSED
    return status


def _apply_policy(
    effect: str, questions: list[dict[str, Any]], precedent_id: str, graph: RuleGraph, policy: EvaluationPolicy
) -> tuple[str, list[dict[str, Any]]]:
    if effect != "bars":
        return effect, questions
    extra: list[dict[str, Any]] = []
    weight = graph.authority.get(precedent_id, {}).get("precedential_weight", "unknown")
    if policy.treat_persuasive_only_bars_as_open and weight != "controlling_in_delaware_courts":
        state = "persuasive_only" if weight == "persuasive" else "weight_unknown"
        extra.append({"kind": "authority", "id": precedent_id, "state": state})
    if policy.require_attested_interpretations and graph.attestation_status(precedent_id) != "attested":
        extra.append({"kind": "attestation", "id": precedent_id, "state": graph.attestation_status(precedent_id)})
    if extra:
        return "open", questions + extra
    return effect, questions


def resolve_bar_condition(claimant: str | None, respondent: str | None) -> tuple[str, str]:
    """Decide one applicability condition of a bar from what each side has said about it.

    Returns (outcome, state) with outcome 'established', 'refuted' or 'open'.

    A bar is the responding party's to establish, and the engine cannot check evidence, so a
    condition is established only when the claimant concedes it and the respondent does not deny
    it. It is refuted when the respondent itself denies it and the claimant does not assert it.
    Everything else is open: one side's assertion never settles a condition by itself.
    """
    c_yes = claimant in ESTABLISHED
    r_yes = respondent in ESTABLISHED
    if c_yes and respondent != "false":
        return "established", "conceded_by_claimant"
    if respondent == "false" and not c_yes:
        return "refuted", "denied_by_respondent"
    if claimant is None and respondent is None:
        return "open", "not_in_record"
    if (c_yes and respondent == "false") or (r_yes and claimant in ("false", "disputed")):
        return "open", "contested"
    if r_yes and claimant is None:
        return "open", "asserted_by_respondent_only"
    if "disputed" in (claimant, respondent):
        return "open", "disputed"
    if claimant == "false" and respondent is None:
        return "open", "denied_by_claimant"
    return "open", "not_established"


def _bar_effect(
    rule: Rule,
    clause: Any,
    premise_status: dict[str, str],
    bar_facts: dict[str, str],
    bar_replies: dict[str, str],
    graph: RuleGraph,
    policy: EvaluationPolicy,
) -> tuple[str, list[dict[str, Any]], str, bool]:
    """Graph-view effect of a `bar` rule: (effect, open questions, detail, addressed).

    `addressed` is True when at least one side has said something about a fact-based condition.
    """
    unknown: list[dict[str, Any]] = []
    addressed = False
    for a in rule.applicability:
        element = str(a["element"])
        source = a["established_by"]
        if source == "contract_flag":
            if not bool(getattr(clause, str(a["flag"]), False)):
                return "none", [], f"bar does not apply: contract lacks {a['flag']}", addressed
        elif source == "premise":
            claimant = bar_replies[element] if element in bar_replies else premise_status.get(element)
            respondent = bar_facts.get(element)
            addressed = addressed or claimant is not None or respondent is not None
            outcome, state = resolve_bar_condition(claimant, respondent)
            if outcome == "refuted":
                return "none", [], f"bar does not apply: {element} is {state}", addressed
            if outcome == "open":
                unknown.append({"kind": "bar_applicability", "id": element, "rule_id": rule.rule_id, "state": state})
    for did in rule.defeated_by:
        defeater = graph.rules_by_id[did]
        states = [premise_status.get(e) for e in defeater.when_elements_established]
        if all(s in ESTABLISHED for s in states):
            return "none", [], f"bar defeated by {did} ({defeater.cited_precedent_id})", addressed
        if all(s in ESTABLISHED or s == "disputed" for s in states):
            disputed = [e for e, s in zip(defeater.when_elements_established, states) if s == "disputed"]
            unknown.append({"kind": "defeater", "id": did, "rule_id": rule.rule_id, "elements": disputed, "state": "disputed"})
    if unknown:
        return "open", unknown, "bar applies only if the open conditions are established", addressed
    effect, questions = _apply_policy("bars", [], rule.cited_precedent_id, graph, policy)
    return effect, questions, "bar applies" if effect == "bars" else "bar withheld by evaluation policy", addressed


def _elements_effect(
    elements: list[str],
    premise_status: dict[str, str],
    needed_by: str,
) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    """Sort a holding's necessary elements into shown-false, not-made-out, and disputed."""
    shown_false: list[str] = []
    not_made_out: list[str] = []
    questions: list[dict[str, Any]] = []
    for element in elements:
        state = premise_status.get(element)
        if state in ESTABLISHED:
            continue
        if state == "false":
            shown_false.append(element)
        elif state == "disputed":
            questions.append({"kind": "fact", "id": element, "state": "disputed", "needed_by": needed_by})
        else:
            not_made_out.append(element)
    return shown_false, not_made_out, questions


def _same_proposition(entry: PrecedentEntry, corpus: dict[str, Any]) -> bool:
    """Whether a supplied precedent entry says what the pinned corpus entry of the same id says."""
    return (
        entry.source_sha256 == corpus.get("source_sha256")
        and entry.verbatim_quote == corpus.get("verbatim_quote")
        and entry.voice == corpus.get("voice")
        and entry.relation_strength == corpus.get("relation_strength")
        and list(entry.required_elements or []) == list(corpus.get("required_elements") or [])
        and list(entry.bars_claim_types or []) == list(corpus.get("bars_claim_types") or [])
    )


def _inputs_sha256(
    claim: TypedClaim, clause: ClausePacket, ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry], policy: EvaluationPolicy,
    bar_facts: dict[str, str], bar_replies: dict[str, str],
    adverse_inference_bps: int, indemnity_recoverable_cents: int | None,
) -> str:
    payload = {
        "claim": asdict(claim),
        "clause": asdict(clause),
        "ctx": asdict(ctx),
        "precedents": {k: asdict(v) for k, v in precedent_index.items()},
        "policy": asdict(policy),
        "bar_facts": bar_facts,
        "bar_replies": bar_replies,
        "adverse_inference_bps": adverse_inference_bps,
        "indemnity_recoverable_cents": indemnity_recoverable_cents,
    }
    return _sha256_text(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str))


def analyze_claim(
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    graph: RuleGraph,
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
    adverse_inference_bps: int = 3500,
    indemnity_recoverable_cents: int | None = None,
    bar_replies: dict[str, str] | None = None,
) -> Analysis:
    """Evaluate one claim through the rule graph, producing the compat reasons and the graph view.

    `bar_facts` carries the responding party's position on each condition of a bar, and
    `bar_replies` the claimant's reply to it (condition -> fact status). A claimant who wants to
    deny a bar's condition does so through `bar_replies`: putting a `false` premise in the claim
    itself defeats the claim under the long-standing premise rules.
    """
    policy = policy or EvaluationPolicy()
    bar_facts = dict(bar_facts or {})
    bar_replies = dict(bar_replies or {})
    reasons: list[str] = []
    steps: list[dict[str, Any]] = []
    open_questions: list[dict[str, Any]] = []

    def add(kind: str, effect: str, detail: str, **extra: Any) -> None:
        step = {"seq": len(steps), "kind": kind, "effect": effect, "detail": detail}
        step.update({k: v for k, v in extra.items() if v is not None})
        steps.append(step)
        for q in extra.get("questions") or []:
            if q not in open_questions:
                open_questions.append(q)

    def refuse(tag: str, kind: str, effect: str = "unsupported", **extra: Any) -> None:
        reasons.append(tag)
        add(kind, effect, tag, legacy_tag=tag, **extra)

    def pin_for(entry: PrecedentEntry) -> dict[str, Any]:
        return graph.source_pin(entry.entry_id, entry)

    if claim.claimant not in ("founder", "investor"):
        refuse(f"invalid_claimant:{claim.claimant}", "submission")
    if claim.claim_type not in VALID_CLAIM_TYPES:
        refuse(f"unknown_claim_type:{claim.claim_type}", "submission")

    # 1. Cited precedents: separate majority holdings from dicta / dissent / reserved questions.
    controlling: list[str] = []
    rejected: list[str] = []
    unknown_citations: list[str] = []
    for cid in claim.cited_entry_ids:
        entry = precedent_index.get(cid)
        if entry is None:
            unknown_citations.append(cid)
            continue
        if entry.voice == "holding" and entry.relation_strength != "not_decided":
            controlling.append(cid)
            add("citation", "supports", f"cites majority holding {cid}", precedent_id=cid, source=pin_for(entry))
        else:
            rejected.append(f"{cid}:{entry.voice}")
            add("citation_rejected", "none", f"{cid} is {entry.voice}, not a majority holding",
                precedent_id=cid, source=pin_for(entry))
    if unknown_citations:
        refuse("unverified_precedent_citation:" + ",".join(unknown_citations), "citation")
    if claim.cited_entry_ids and not controlling and not unknown_citations:
        refuse("non_holding_authority_only:" + ",".join(rejected), "citation")
    if claim.claim_type in graph.holding_required_claim_types and not controlling:
        refuse(f"missing_controlling_holding_for_doctrinal_claim:{claim.claim_type}", "citation")

    premise_status = {p.premise_id: p.status for p in claim.premises}
    premise_ok_ids = {
        p.premise_id for p in claim.premises if p.status in ("verified_exhibit", "stipulated", "disputed")
    }
    pol = graph.holding_bar_policy.get(claim.claim_type, {})

    def cure_precondition_met() -> bool:
        return (not clause.cure_notice_required_for_cause) or (
            ctx.written_cure_notice_given and ctx.cure_days_afforded >= clause.cure_window_days
        )

    # Graph-view effect of each rule that targets this claim type, computed once.
    rule_effects: dict[str, tuple[str, list[dict[str, Any]], str]] = {}
    bar_addressed: dict[str, bool] = {}
    for rule in graph.rules:
        if rule.target_claim_type != claim.claim_type:
            continue
        if rule.kind == "bar":
            effect, questions, detail, addressed = _bar_effect(
                rule, clause, premise_status, bar_facts, bar_replies, graph, policy
            )
            rule_effects[rule.rule_id] = (effect, questions, detail)
            bar_addressed[rule.rule_id] = addressed
        elif rule.kind == "necessary_elements":
            flag = rule.trigger_contract_flag
            if flag and not bool(getattr(clause, str(flag), False)):
                rule_effects[rule.rule_id] = ("none", [], f"rule does not apply: contract lacks {flag}")
                continue
            if rule.satisfied_by_contract_check:
                # The contract's own condition decides it; the holding's elements describe the
                # contract in that case, not this one.
                if rule.satisfied_by_contract_check == "cure_precondition_met" and cure_precondition_met():
                    rule_effects[rule.rule_id] = ("none", [], "the contract's notice-and-cure condition is met")
                else:
                    effect, questions = _apply_policy("bars", [], rule.cited_precedent_id, graph, policy)
                    rule_effects[rule.rule_id] = (effect, questions, "the contract's notice-and-cure condition is not met")
                continue
            corpus_elements = graph.necessary_elements(rule)
            shown_false, not_made_out, questions = _elements_effect(corpus_elements, premise_status, rule.cited_precedent_id)
            uncited = (
                "holding_cited_as_controlling" in pol.get("overcome_when", [])
                and rule.cited_precedent_id not in controlling
            )
            if shown_false:
                effect, qs = _apply_policy("bars", [], rule.cited_precedent_id, graph, policy)
                rule_effects[rule.rule_id] = (effect, qs, "necessary element shown false: " + ", ".join(shown_false))
            elif not_made_out:
                rule_effects[rule.rule_id] = ("unsupported", [], "necessary element not in the record: " + ", ".join(not_made_out))
            elif uncited:
                rule_effects[rule.rule_id] = ("unsupported", [], "necessary elements shown but the holding is not cited")
            elif questions:
                rule_effects[rule.rule_id] = ("open", questions, "necessary elements are disputed")
            else:
                rule_effects[rule.rule_id] = ("none", [], "necessary elements established")
    emitted_rules: set[str] = set()

    # 2. Bars declared in the rule graph. The compat view refuses on the contract term alone; the
    #    graph view applies the bar on its conditions, whether or not that term is in the packet.
    for rule in graph.rules:
        if rule.kind != "bar" or rule.target_claim_type != claim.claim_type:
            continue
        effect, questions, detail = rule_effects[rule.rule_id]
        flag_on = bool(getattr(clause, str(rule.trigger_contract_flag), False))
        tag = None
        if flag_on:
            tag = str(rule.legacy_reason_tag)
            reasons.append(tag)
        elif not (effect == "bars" or (effect == "open" and bar_addressed[rule.rule_id])):
            continue
        emitted_rules.add(rule.rule_id)
        add("rule_bar", effect, detail, legacy_tag=tag, rule_id=rule.rule_id,
            precedent_id=rule.cited_precedent_id, source=graph.source_pin(rule.cited_precedent_id),
            questions=questions or None)

    # 3. Holdings in the supplied corpus that bar this claim type.
    for h in precedent_index.values():
        if h.voice != "holding" or h.relation_strength == "not_decided":
            continue
        if claim.claim_type not in h.bars_claim_types:
            continue
        flag = pol.get("requires_contract_flag")
        if flag and not bool(getattr(clause, str(flag), False)):
            continue
        conditions = list(pol.get("overcome_when", []))
        # Compat: refused unless every condition holds. Conditions are tested in order and testing
        # stops at the first failure, as the original code did.
        compat_overcome = bool(conditions)
        for cond in conditions:
            if cond == "cure_precondition_met":
                compat_overcome = cure_precondition_met()
            elif cond == "holding_cited_as_controlling":
                compat_overcome = h.entry_id in controlling
            elif cond == "holding_elements_established":
                compat_overcome = set(h.required_elements).issubset(premise_ok_ids)
            if not compat_overcome:
                break

        corpus = graph.cases.get(h.entry_id)
        rule = graph.rule_for_precedent(h.entry_id, claim.claim_type)
        linked = rule is not None and corpus is not None and _same_proposition(h, corpus)
        if linked:
            effect, questions, detail = rule_effects[rule.rule_id]
            emitted_rules.add(rule.rule_id)
        else:
            # A holding the rule graph does not know (or a supplied entry that differs from the
            # pinned one of the same id): apply it as supplied, and say so.
            if conditions:
                shown_false, not_made_out, questions = _elements_effect(
                    list(h.required_elements or []), premise_status, h.entry_id
                )
                failed = list(shown_false)
                if "cure_precondition_met" in conditions and not cure_precondition_met():
                    failed.append("cure precondition")
                uncited = "holding_cited_as_controlling" in conditions and h.entry_id not in controlling
                if failed:
                    effect, questions = _apply_policy("bars", [], h.entry_id, graph, policy)
                    detail = "necessary condition fails: " + ", ".join(failed)
                elif not_made_out:
                    effect, questions, detail = "unsupported", [], "necessary element not in the record: " + ", ".join(not_made_out)
                elif uncited:
                    effect, questions, detail = "unsupported", [], "necessary elements shown but the holding is not cited"
                elif questions:
                    effect, detail = "open", "necessary elements are disputed"
                else:
                    effect, detail = "none", "necessary elements established"
            else:
                effect, questions = _apply_policy("bars", [], h.entry_id, graph, policy)
                detail = "holding bars this claim type"
            detail += (
                " (supplied entry differs from the pinned corpus entry of the same id)"
                if corpus is not None and not _same_proposition(h, corpus)
                else " (holding is not linked to a rule in the rule graph)"
            )

        tag = None
        if not compat_overcome:
            tag = f"barred_by_precedent_holding:{h.entry_id}"
            if tag in reasons:
                tag = None
            else:
                reasons.append(tag)
        if tag is None and effect == "none" and not questions:
            continue
        add("holding_bar", effect, detail, legacy_tag=tag, rule_id=rule.rule_id if linked else None,
            precedent_id=h.entry_id, source=pin_for(h), questions=questions or None)

    # 3b. Necessary-element rules of the graph that the supplied corpus did not bring into play.
    #     The graph's own pinned holding applies whatever the caller chose to supply.
    for rule in graph.rules:
        if rule.kind != "necessary_elements" or rule.target_claim_type != claim.claim_type:
            continue
        if rule.rule_id in emitted_rules:
            continue
        effect, questions, detail = rule_effects[rule.rule_id]
        if effect == "none":
            continue
        add("rule_necessary_elements", effect, detail, rule_id=rule.rule_id,
            precedent_id=rule.cited_precedent_id, source=graph.source_pin(rule.cited_precedent_id),
            questions=questions or None)

    # 4. Conditions the contract itself imposes.
    if claim.claim_type == "cause_repurchase_forfeiture" and clause.cure_notice_required_for_cause:
        term = {"type": "contract_term", "field": "cure_window_days", "value": clause.cure_window_days}
        if not ctx.written_cure_notice_given:
            refuse("missing_written_cure_notice_precondition", "contract_term", "bars", source=term)
        elif ctx.cure_days_afforded < clause.cure_window_days:
            refuse(f"insufficient_cure_window_days:{ctx.cure_days_afforded}<{clause.cure_window_days}",
                   "contract_term", "bars", source=term)

    if claim.claim_type == "indemnity_breach_reimbursement":
        if ctx.days_since_closing > clause.indemnity_survival_days:
            refuse(f"expired_indemnity_survival_window:{ctx.days_since_closing}>{clause.indemnity_survival_days}",
                   "contract_term", "bars",
                   source={"type": "contract_term", "field": "indemnity_survival_days",
                           "value": clause.indemnity_survival_days})
        if indemnity_recoverable_cents is not None and indemnity_recoverable_cents <= 0:
            refuse(f"below_indemnity_basket:{claim.gross_damages_cents}<={clause.indemnity_basket_cents}",
                   "contract_term", "bars",
                   source={"type": "contract_term", "field": "indemnity_basket_cents",
                           "value": clause.indemnity_basket_cents})

    # 5. Required elements, from the claim and from the holdings it relies on.
    holding_required: set[str] = set()
    for cid in controlling:
        holding_required.update(precedent_index[cid].required_elements)
    all_required = set(claim.required_elements) | holding_required
    if not all_required and not claim.premises:
        refuse("empty_premise_tree", "elements")
    missing = sorted(req for req in all_required if req not in premise_status)
    if missing:
        refuse("missing_required_elements:" + ",".join(missing), "elements")

    # 6. Factual premises.
    has_disputed = False
    adverse_shift = 0
    for p in claim.premises:
        if p.status not in VALID_FACT_STATUSES:
            refuse(f"invalid_fact_status:{p.premise_id}:{p.status}", "premise")
        elif p.status in ("false", "missing"):
            refuse(f"unsatisfied_factual_premise:{p.premise_id}:{p.status}", "premise")
        elif p.status == "disputed":
            has_disputed = True
            if p.party_withholding_evidence == claim.claimant:
                adverse_shift -= adverse_inference_bps
            elif p.party_withholding_evidence in ("founder", "investor"):
                adverse_shift += adverse_inference_bps
            add("premise", "open", f"premise {p.premise_id} is disputed",
                questions=[{"kind": "fact", "id": p.premise_id, "state": "disputed"}],
                source={"type": "premise", "premise_id": p.premise_id, "evidence_ref": p.evidence_ref})

    coverage = graph.coverage_for(claim.claim_type)
    status = _fold_status(steps, coverage["level"])
    return Analysis(
        claim_id=claim.claim_id,
        claim_type=claim.claim_type,
        compat_reasons=reasons,
        controlling_holdings=controlling,
        rejected_non_holdings=rejected,
        has_disputed=has_disputed,
        adverse_shift_bps=adverse_shift,
        status=status,
        open_questions=open_questions,
        coverage=coverage,
        steps=steps,
        graph_hash=graph.graph_hash,
        inputs_sha256=_inputs_sha256(claim, clause, ctx, precedent_index, policy, bar_facts, bar_replies,
                                     adverse_inference_bps, indemnity_recoverable_cents),
    )


def canonical_form(value: Any) -> str:
    """Plain canonical JSON of a record or field. Comparisons in replay go through this, so they
    do not depend on the compared objects' own equality methods, and `False` does not pass for `0`."""
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=repr)


def check_derivation_consistency(analysis: Analysis, graph: RuleGraph) -> list[str]:
    """Check a derivation against the graph without the claim's inputs. Returns problems found.

    This is a consistency check only. It confirms the record was produced against this version of
    the graph, that every rule and corpus precedent it names exists, has the right kind and
    carries exactly the source the graph holds for it, and that the status and compat reasons
    follow from the steps. It cannot tell whether the steps are the right ones for the claim:
    use `replay_derivation`, which needs the inputs, for that.
    """
    problems: list[str] = []
    if analysis.graph_hash != graph.graph_hash:
        problems.append("derivation was produced against a different version of the rule graph")
    listed: list[dict[str, Any]] = []
    well_formed = True
    for expected_seq, step in enumerate(analysis.steps):
        if not isinstance(step, dict):
            problems.append(f"step {expected_seq}: not a step record")
            well_formed = False
            continue
        where = f"step {step.get('seq')}"
        if step.get("seq") != expected_seq:
            problems.append(f"{where}: out of sequence")
        effect = step.get("effect")
        kind = step.get("kind")
        if effect not in ("bars", "unsupported", "open", "none", "supports"):
            problems.append(f"{where}: unknown effect {effect!r}")
            well_formed = False
        if kind == "citation_rejected" and effect != "none":
            problems.append(f"{where}: a rejected citation cannot have effect {effect!r}")
        for q in step.get("questions") or []:
            if q not in listed:
                listed.append(q)
        rule_id = step.get("rule_id")
        if rule_id is not None:
            rule = graph.rules_by_id.get(rule_id)
            if rule is None:
                problems.append(f"{where}: rule {rule_id!r} is not in the graph")
                continue
            if rule.kind not in ("bar", "necessary_elements"):
                problems.append(f"{where}: rule {rule_id} is a {rule.kind} rule and cannot dispose of a claim")
            if rule.target_claim_type != analysis.claim_type:
                problems.append(f"{where}: rule {rule_id} does not target {analysis.claim_type}")
            if step.get("precedent_id") != rule.cited_precedent_id:
                problems.append(f"{where}: rule {rule_id} cites {rule.cited_precedent_id}, step says {step.get('precedent_id')}")
        pid = step.get("precedent_id")
        source = step.get("source") or {}
        if pid is not None:
            pin_status = source.get("pin_status")
            if pid not in graph.cases:
                if pin_status != "not_in_corpus":
                    problems.append(f"{where}: {pid} is not in the pinned corpus but is not marked as such")
            elif pin_status == "differs_from_corpus":
                if rule_id is not None:
                    problems.append(f"{where}: a supplied entry that differs from the corpus cannot carry rule {rule_id}")
            else:
                entry = graph.cases[pid]
                if kind != "citation_rejected" and entry.get("voice") != "holding":
                    problems.append(f"{where}: {pid} is {entry.get('voice')}, not a holding")
                if graph.pin_status.get(pid) != "verified":
                    problems.append(f"{where}: pin for {pid} does not verify")
                if source != graph.source_pin(pid):
                    problems.append(f"{where}: source recorded for {pid} differs from the corpus")
    if listed != analysis.open_questions:
        problems.append("open questions do not match the steps")
    if well_formed:
        refolded = _fold_status(analysis.steps, graph.coverage_for(analysis.claim_type)["level"])
        if refolded != analysis.status:
            problems.append(f"status {analysis.status} does not follow from the steps (they give {refolded})")
        tags = [s["legacy_tag"] for s in analysis.steps if s.get("legacy_tag")]
        if tags != analysis.compat_reasons:
            problems.append("compat refusal reasons do not match the derivation")
    return problems


def replay_derivation(
    analysis: Analysis,
    graph: RuleGraph,
    claim: TypedClaim,
    clause: ClausePacket,
    ctx: CapTableAndDisputeContext,
    precedent_index: dict[str, PrecedentEntry],
    policy: EvaluationPolicy | None = None,
    bar_facts: dict[str, str] | None = None,
    adverse_inference_bps: int = 3500,
    indemnity_recoverable_cents: int | None = None,
    bar_replies: dict[str, str] | None = None,
) -> list[str]:
    """Re-run the evaluation from its inputs and compare it with a recorded derivation.

    Returns a list of problems; empty means the record is exactly what this engine and this
    version of the graph produce from these inputs, and that these are the inputs the record was
    made from (the record carries a hash of them). An edit to the steps, sources, open questions,
    status or compat reasons of the `Analysis` is therefore detected.

    What this does not show: that the engine or the rules are right. The re-run uses the same
    engine, so a mistake in a rule or in the engine reproduces faithfully.
    """
    fresh = analyze_claim(
        claim, clause, ctx, precedent_index, graph, policy=policy, bar_facts=bar_facts,
        adverse_inference_bps=adverse_inference_bps, indemnity_recoverable_cents=indemnity_recoverable_cents,
        bar_replies=bar_replies,
    )
    try:
        problems = check_derivation_consistency(analysis, graph)
        if canonical_form(analysis.inputs_sha256) != canonical_form(fresh.inputs_sha256):
            problems.append("the record was not made from these inputs (inputs hash differs)")
        for name in ("claim_id", "claim_type", "graph_hash", "status", "coverage", "open_questions",
                     "compat_reasons", "controlling_holdings", "rejected_non_holdings", "has_disputed",
                     "adverse_shift_bps"):
            if canonical_form(getattr(analysis, name)) != canonical_form(getattr(fresh, name)):
                problems.append(f"{name} differs from a fresh evaluation of the same inputs")
        recorded_steps = list(analysis.steps)
        if len(recorded_steps) != len(fresh.steps):
            problems.append(f"derivation has {len(recorded_steps)} steps; a fresh evaluation has {len(fresh.steps)}")
        else:
            for recorded, expected in zip(recorded_steps, fresh.steps):
                if canonical_form(recorded) != canonical_form(expected):
                    problems.append(f"step {expected['seq']} differs from a fresh evaluation of the same inputs")
    except Exception as exc:  # a malformed record is a failed replay, not a crash
        return [f"record is malformed and cannot be replayed: {type(exc).__name__}: {exc}"]
    return problems


def _cite(source: dict[str, Any] | None) -> tuple[str, str]:
    """Citation bracket for a step's source and its check: 'verified', 'unverified' or 'derived'.

    'verified' is reserved for a precedent whose saved opinion hashes correctly and contains the
    quote in the right opinion. 'derived' marks a statement with no external source at all.
    """
    if not source:
        return "[no external source]", "derived"
    kind = source.get("type")
    if kind == "precedent":
        if source.get("pin_status") in ("not_in_corpus", "differs_from_corpus"):
            label = "NOT IN PINNED CORPUS" if source["pin_status"] == "not_in_corpus" else "DIFFERS FROM PINNED CORPUS"
            return f"[{source.get('entry_id')} | {label}]", "unverified"
        text = (
            f"[{source['case_name']}, {source['citation']} | {source['voice']} | "
            f"sha256:{source['source_sha256'][:12]} | pin:{source['pin_status']} | "
            f"weight:{source['precedential_weight']} | later treatment:{source['subsequent_treatment']} | "
            f"interpretation:{source['interpretation']}]"
        )
        return text, "verified" if source.get("pin_status") == "verified" else "unverified"
    if kind == "contract_term":
        return f"[contract term {source.get('field')}={source.get('value')!r} | UNPINNED]", "unverified"
    if kind == "premise":
        return f"[premise {source.get('premise_id')} | evidence:{source.get('evidence_ref') or 'none'} | UNPINNED]", "unverified"
    return "[unknown source]", "unverified"


def explain(analysis: Analysis, graph: RuleGraph) -> list[dict[str, Any]]:
    """Render the derivation as sentences, each with its source and an `authority_check` of
    'verified', 'unverified' or 'derived'.

    `authority_check` is about the cited authority only: 'verified' means the opinion is the
    pinned one and contains the quote. It says nothing about whether the authority was applied to
    true facts. Contract terms and facts in the claim path are not pinned, so every sentence also
    carries `facts_pinned: False`, and the closing result sentence, which is 'derived', says so.
    """
    out: list[dict[str, Any]] = []
    for step in analysis.steps:
        cite, check = _cite(step.get("source"))
        rule = graph.rules_by_id.get(step.get("rule_id", ""))
        why = f" {rule.rationale}" if rule is not None else ""
        lead = {
            "bars": "Disposes of the claim",
            "unsupported": "Claim not made out as submitted",
            "open": "Left open",
            "supports": "Authority relied on",
            "none": "Considered, no effect",
        }.get(step.get("effect"), "Unrecognised step")
        out.append(
            {
                "seq": step.get("seq"),
                "text": f"{lead}: {step.get('detail')}.{why} {cite}",
                "authority_check": check,
                "facts_pinned": False,
                "effect": step.get("effect"),
            }
        )
    coverage = analysis.coverage
    unverified = sum(1 for s in out if s["authority_check"] == "unverified" and s["effect"] != "none")
    out.append(
        {
            "seq": len(analysis.steps),
            "text": (
                f"Result for claim {analysis.claim_id} ({analysis.claim_type}): {analysis.status}. "
                f"Coverage of this claim type is '{coverage['level']}' "
                f"({len(coverage['rule_ids'])} encoded rule(s)); {len(analysis.open_questions)} open question(s); "
                f"{unverified} step(s) rest on an unverified source; contract terms and facts are not pinned. "
                f"[derived | rule graph sha256:{analysis.graph_hash[:12]}]"
            ),
            "authority_check": "derived",
            "facts_pinned": False,
            "effect": "result",
        }
    )
    return out
