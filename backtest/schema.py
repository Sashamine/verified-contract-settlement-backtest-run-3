"""Case files, text regions, pins, and what the role models may return.

A case file is written by the operator and contains nothing a model produced: where the opinion
came from, which names to redact, and two markers that split the opinion into regions.

    before facts_start_marker                      introduction: meant to be shown to no one
    facts_start_marker .. analysis_start_marker    FACTS region: all that screeners and formalizers see
    analysis_start_marker .. end                   ANALYSIS region: all that labelers see

The loader cannot check that the markers are in the right place. Two things stand in for that: a
phrase screen here, and the screeners, who are asked whether the FACTS region gives the ruling away.
A case that either flags is kept in the sample and its claims are excluded, visibly.

Three kinds of model run, each recorded by `harness.model_run`:

    screen:<case_id>     a screener reads the FACTS region and says whether it gives the ruling away
    label:<case_id>      a labeler reads the ANALYSIS region and says, for each count, what kind of
                         claim it is and what the court did with it
    formalize:<case_id>  a formalizer reads the FACTS region and answers the questionnaire

A claim is identified by its kind (fraud, implied covenant, promissory estoppel), not by a count
number: courts number counts in their analysis far more often than in their background, so a count
label cannot be relied on to appear in both regions. A kind of claim is scored in a case only when
at least two labeler families each find exactly one count of that kind and none finds several or
none. A label counts toward agreement only if its quote is found in the ANALYSIS region.
"""
from __future__ import annotations

import datetime
import functools
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

MIN_QUOTE_CHARS = 20
MAX_COUNT_LABEL_CHARS = 40
MAX_REDACTION_CHARS = 60
MAX_REDACTION_WORDS = 6
ROLES_OF_RUN = ("screen", "label", "formalize")
POSTURES = frozenset({"motion_to_dismiss"})
# The rule graph states Delaware law, so only courts applying Delaware law are in scope: the Delaware
# state courts, and (from protocol version 3) federal courts deciding a count under Delaware law,
# which predict how the Delaware Supreme Court would rule. Which kind of court decided is recorded,
# so results can be split by it.
DELAWARE_COURTS = frozenset({"Delaware Court of Chancery", "Delaware Superior Court", "Delaware Supreme Court"})
FEDERAL_COURTS = frozenset({"United States District Court", "United States Court of Appeals"})
COURTS = DELAWARE_COURTS | FEDERAL_COURTS
GOVERNING_LAW = "Delaware"

CATEGORIES = ("fraud", "implied_covenant", "promissory_estoppel", "other")
SCORED_CATEGORIES = frozenset(CATEGORIES) - {"other"}
DISPOSITIONS = ("dismissed", "survived", "split_by_source", "dismissed_by_source", "partial", "other")
BY_SOURCE = ("split_by_source", "dismissed_by_source")  # fraud counts only; the ground is always anti_reliance
# Grounds the engine models: the rule that should fire, and the one claim category each belongs to.
GROUND_TO_RULE = {
    "anti_reliance": "R1_ANTI_RELIANCE_BAR",
    "express_right_bars_implied_covenant": "R2_EXPRESS_RIGHT_BAR",
    "contract_governs_bars_estoppel": "R3_INTEGRATION_BAR",
}
GROUND_CATEGORY = {
    "anti_reliance": "fraud",
    "express_right_bars_implied_covenant": "implied_covenant",
    "contract_governs_bars_estoppel": "promissory_estoppel",
}
# Grounds courts often use that the engine does not model. They are labelled so that they are not
# mistaken for the modelled grounds, and reported.
UNMODELLED_GROUNDS = ("integration_clause_bars_promissory_fraud", "implied_covenant_no_gap_or_duplicative", "other_ground")
DISMISSAL_GROUNDS = tuple(GROUND_TO_RULE) + UNMODELLED_GROUNDS
# For a count that survived: what the court did with the modelled bar for that kind of count.
SURVIVOR_NOTES = ("bar_rejected", "bar_not_decided", "bar_not_raised")
FAMILY_DISAGREES = "__family_disagrees__"
NO_COUNT = "__no_count_of_this_kind__"
SEVERAL_COUNTS = "__several_counts_of_this_kind__"
UNUSABLE_LABEL = "__unusable_label__"
_MARKER_REASONS = {
    FAMILY_DISAGREES: "models of one family disagree",
    SEVERAL_COUNTS: "a labeler found more than one count of this kind",
    NO_COUNT: "a labeler found no count of this kind",
    UNUSABLE_LABEL: "a labeler's ruling for a count of this kind was malformed",
}
# Markers about which counts exist. These count as dissent whichever family they come from.
_IDENTITY_MARKERS = (SEVERAL_COUNTS, NO_COUNT)
_NUMBERED_COUNT = re.compile(r"^count [ivxlc0-9]+$")

# A redaction may only put one of these role words (optionally numbered) in place of a name, so a
# redaction cannot be used to write anything into the text a model sees.
ROLES = ("BUYER", "SELLER", "COMPANY", "FOUNDER", "INVESTOR", "PARENT", "TARGET", "LENDER", "BORROWER", "EMPLOYER",
         "EMPLOYEE", "PARTNER", "MANAGER", "MEMBER", "LICENSOR", "LICENSEE", "PERSON", "ENTITY", "PRODUCT", "PLACE")
ROLE_TOKEN = re.compile(r"^\[(?:" + "|".join(ROLES) + r")(?: [1-9][0-9]?)?\]$")
NAME_CONNECTORS = frozenset({"of", "the", "and", "de", "la", "van", "von", "&", "for"})
MAX_REDACTIONS = 60
# Phrases that should not appear in a FACTS region: they usually mean a marker is misplaced or the
# background announces the ruling. A screen, not a proof.
# It lists only words in the court's own voice: a background that reports a party arguing that a
# claim "must be dismissed" does not give the ruling away.
LEAK_PATTERNS = tuple(re.compile(p) for p in (
    r"\b(?:this (?:decision|opinion|court|ruling)|the court|i) (?:therefore |accordingly |thus |now )?"
    r"(?:grants?|den(?:y|ies)|dismiss(?:es)?|holds?|concludes?|finds?)\b",
    r"\b(?:is|are) (?:therefore |hereby |accordingly )?(?:dismissed|granted|denied)\b",
    r"\bwill be (?:dismissed|granted|denied)\b",
    r"\bsurvives? (?:the motion|dismissal)\b",
    r"\bfor the (?:following )?reasons\b",
    r"\bit is so ordered\b",
))
# Words in a caption that are not names. Every other caption word must be redacted.
CAPTION_STOPWORDS = frozenset(
    """holdings holding company corporation corp partners partnership group capital inc llc llp ltd limited trust
    fund funds management international technologies technology systems services litigation stockholder
    stockholders shareholder shareholders derivative matter estate versus synthetic fixture associates
    enterprises industries investments investors ventures global national american acquisition the and for
    behalf itself individually others similarly situated plaintiff plaintiffs defendant defendants""".split()
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def is_iso_date(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def normalize_count(label: Any) -> str:
    """'Count I.' and ' count  i ' are the same count. Unicode look-alikes are folded first."""
    text = unicodedata.normalize("NFKC", label if isinstance(label, str) else "").casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text).split())


def normalize_name(name: Any) -> str:
    return re.sub(r"\s+", " ", str(name).strip().lower())


_TYPOGRAPHY = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u00a0": " "})


@functools.lru_cache(maxsize=16)
def _canon(text: str) -> str:
    """Text as compared for quoting: Unicode-normalised, typographic quotes and dashes made plain,
    runs of whitespace collapsed. Models rarely reproduce those exactly, and they carry no meaning."""
    return " ".join(unicodedata.normalize("NFKC", text).translate(_TYPOGRAPHY).split())


def quote_in(text: str, quote: Any) -> bool:
    """A real pin: at least MIN_QUOTE_CHARS copied from the text. It shows the words are there, not
    what they mean. No offset is asked for: models miscount characters, and a miss would prove nothing."""
    return isinstance(quote, str) and len(_canon(quote)) >= MIN_QUOTE_CHARS and _canon(quote) in _canon(text)


def blind_text(text: str, redactions: list[dict[str, str]]) -> str:
    for r in sorted(redactions, key=lambda r: len(r["find"]), reverse=True):
        text = text.replace(r["find"], r["replace"])
    return text


@dataclass(frozen=True)
class LoadedCase:
    data: dict[str, Any]
    facts: str
    analysis: str
    file_sha256: str
    case_ref: str
    blinding_flags: tuple[str, ...] = field(default=())

    @property
    def case_id(self) -> str:
        return self.data["case_id"]


_REQUIRED = ("case_id", "caption", "court", "governing_law", "decision_date", "posture", "source_url", "selection_note",
             "opinion_file", "opinion_sha256", "redactions", "facts_start_marker", "analysis_start_marker")
_TEXT_FIELDS = tuple(k for k in _REQUIRED if k != "redactions")


def _word_in(word: str, text: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text, flags=re.IGNORECASE) is not None


def load_case(path: Path, root: Path = ROOT) -> tuple[LoadedCase | None, list[str]]:
    """Load and validate a case file. A case with any problem is not usable: returns (None, problems).

    Signs that the FACTS region may give the ruling away are not problems: the case loads with
    `blinding_flags`, stays in the sample, and its claims are excluded where everyone can see.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        return None, [f"{path.name}: cannot read: {type(exc).__name__}"]
    if not isinstance(data, dict):
        return None, [f"{path.name}: not an object"]
    problems: list[str] = [f"missing field {key}" for key in _REQUIRED if key not in data]
    extra = set(data) - set(_REQUIRED) - {"schema_version", "citation", "notes"}
    if extra:
        problems.append(f"unexpected fields {sorted(extra)}: a case file holds nothing a model produced")
    problems += [f"{key} must be text" for key in _TEXT_FIELDS if key in data and not isinstance(data[key], str)]
    if problems:
        return None, [f"{path.name}: {p}" for p in problems]
    where = data["case_id"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", where):
        return None, [f"{path.name}: case_id may contain only letters, digits, '.', '_' and '-'"]
    if data["posture"] not in POSTURES:
        problems.append(f"posture {data['posture']!r} is out of scope: only motion_to_dismiss rulings are scored")
    if data["court"] not in COURTS:
        problems.append(f"court {data['court']!r} is out of scope: must be one of {sorted(COURTS)}")
    if data["governing_law"] != GOVERNING_LAW:
        problems.append("governing_law must be 'Delaware': the rule graph states Delaware law only")
    if not is_iso_date(data["decision_date"]):
        problems.append("decision_date must be a real date, YYYY-MM-DD")
    if len(data["selection_note"].strip()) < 20:
        problems.append("selection_note must say how this opinion was found (search terms and date range)")

    opinion_rel = Path(data["opinion_file"])
    if len(data["opinion_file"]) > 200 or "\x00" in data["opinion_file"] or ".." in opinion_rel.parts or opinion_rel.is_absolute():
        return None, [f"{where}: opinion_file must be a short path inside the repository"]
    try:
        raw = (root / opinion_rel).read_bytes()
    except OSError:
        return None, [f"{where}: opinion file {data['opinion_file']} is missing"]
    if sha256_bytes(raw) != data["opinion_sha256"]:
        return None, [f"{where}: opinion file does not match opinion_sha256"]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, [f"{where}: opinion file is not UTF-8 text"]

    redactions = data["redactions"]
    if not isinstance(redactions, list) or not all(
        isinstance(r, dict) and isinstance(r.get("find"), str) and isinstance(r.get("replace"), str) for r in redactions
    ):
        return None, [f"{where}: redactions must be a list of find/replace pairs"]
    if len(redactions) > MAX_REDACTIONS:
        problems.append(f"more than {MAX_REDACTIONS} redactions: redactions remove names, not the story")
    for r in redactions:
        find = r["find"]
        words = find.split()
        if len(find) < 3:
            problems.append(f"redaction {find!r} is too short to be a name")
        if not all(w[:1].isupper() or w[:1].isdigit() or w.lower() in NAME_CONNECTORS for w in words) or not find[:1].isupper():
            problems.append(f"redaction {find[:30]!r} does not look like a name: every word of a name starts with a capital")
        if len(find) > MAX_REDACTION_CHARS or len(find.split()) > MAX_REDACTION_WORDS or "\n" in find:
            problems.append(f"redaction {find[:30]!r}... is too long to be a name: redactions remove names, not passages")
        if not ROLE_TOKEN.fullmatch(r["replace"]):
            problems.append(f"redaction replacement {r['replace']!r} must be a bracketed role from the fixed list, such as [BUYER] or [PERSON 2]")
        if find not in text:
            problems.append(f"redaction {find!r} does not occur in the opinion")
    blinded = blind_text(text, redactions)

    marks = []
    for key in ("facts_start_marker", "analysis_start_marker"):
        marker = data[key]
        if len(marker) < 5 or blinded.count(marker) != 1:
            return None, [f"{where}: {key} must occur exactly once in the blinded opinion"]
        marks.append(blinded.index(marker))
    facts_start, analysis_start = marks
    if not facts_start < analysis_start:
        return None, [f"{where}: facts_start_marker must come before analysis_start_marker"]
    facts, analysis = blinded[facts_start:analysis_start], blinded[analysis_start:]
    if len(facts) < 200:
        problems.append("the FACTS region is too short to be a background section")
    if len(analysis) < 200:
        problems.append("the ANALYSIS region is too short to contain the court's rulings")

    # The caption must be the opinion's own, and none of its names may survive blinding.
    words = re.findall(r"[A-Za-z][A-Za-z0-9&'-]{2,}", data["caption"])
    # Generic company words are not names, unless the caption has nothing else.
    names = [w for w in words if w.lower() not in CAPTION_STOPWORDS] or [w for w in words if w.lower() not in ("the", "and", "for")]
    if not names:
        problems.append("the caption has no party name of three letters or more in it")
    for word in names:
        if not _word_in(word, text):
            problems.append(f"the caption word {word!r} does not occur in the opinion: the caption must be the opinion's own")
        elif _word_in(word, facts) or _word_in(word, analysis):
            problems.append(f"the caption word {word!r} still appears after blinding: add a redaction")
    if problems:
        return None, [f"{where}: {p}" for p in problems]

    lowered = " ".join(facts.lower().split())
    hits = sorted({m.group(0) for pattern in LEAK_PATTERNS for m in pattern.finditer(lowered)})
    flags = tuple(f"the FACTS region contains {phrase!r}" for phrase in hits)
    # The id shown to models is derived from the opinion, so it cannot carry a party name or a hint.
    case_ref = "case-" + sha256_bytes(("backtest-case:" + data["opinion_sha256"]).encode())[:12]
    return LoadedCase(data=data, facts=facts, analysis=analysis, file_sha256=sha256_file(path), case_ref=case_ref,
                      blinding_flags=flags), []


# ----------------------------------------------------------------------------- role responses


def parse_json_response(text: str) -> tuple[Any, list[str]]:
    """The JSON object in a model's answer. Code fences and words around the object are tolerated."""
    body = text.strip()
    candidates = [body]
    if "{" in body and "}" in body:
        candidates.append(body[body.index("{"): body.rindex("}") + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate), []
        except (ValueError, RecursionError):
            continue
    return None, ["response is not usable JSON"]


def says_ruling_revealed(response: Any) -> bool:
    """Whether a screener's answer, usable or not, says the FACTS region gives the ruling away."""
    return isinstance(response, dict) and isinstance(response.get("ruling_revealed"), dict) and response["ruling_revealed"].get("answer") == "yes"


def validate_screen(case: LoadedCase, response: Any) -> tuple[list[str], dict[str, Any] | None, list[str]]:
    """A screener's answer to one question: does the FACTS region reveal how the court ruled?
    Returns (fatal problems, cleaned response, notes)."""
    if not isinstance(response, dict):
        return ["response must be an object"], None, []
    problems = []
    if response.get("case_ref") != case.case_ref:
        problems.append(f"case_ref is not {case.case_ref!r}")
    if set(response) - {"case_ref", "ruling_revealed"}:
        problems.append("unexpected fields")
    revealed = response.get("ruling_revealed")
    if not isinstance(revealed, dict) or revealed.get("answer") not in ("yes", "no") or set(revealed) - {"answer", "quote"}:
        problems.append("ruling_revealed needs an answer of yes or no")
    if problems:
        return problems, None, []
    return [], {"ruling_revealed": revealed["answer"]}, []


def validate_labels(case: LoadedCase, response: Any) -> tuple[list[str], dict[str, Any] | None, list[str]]:
    """A labeler's reading of each count: what kind of claim it is and what the court did with it,
    pinned to the ANALYSIS region.

    Returns (fatal problems, cleaned response, notes). A fatal problem makes the whole run unusable.
    A single malformed label is dropped with a note. A well-formed label whose quote is not in the
    text is kept as unpinned: it can still disagree with other labelers but does not count toward
    agreement.
    """
    if not isinstance(response, dict) or not isinstance(response.get("claims"), list):
        return ["response must be an object with a list of claims"], None, []
    problems = []
    if response.get("case_ref") != case.case_ref:
        problems.append(f"case_ref is not {case.case_ref!r}")
    if set(response) - {"case_ref", "claims"}:
        problems.append("unexpected fields")
    claims = response["claims"]
    if not all(isinstance(c, dict) for c in claims):
        problems.append("every claim must be an object")
    elif not all(isinstance(c.get("count_label"), str) and normalize_count(c["count_label"]) for c in claims):
        problems.append("every claim needs a count_label in words")
    else:
        counts = [normalize_count(c["count_label"]) for c in claims]
        if len(set(counts)) != len(counts):
            problems.append("a count_label appears twice")
    if problems:
        return problems, None, []
    kept, notes = [], []
    for c in claims:
        where = f"count {c['count_label'][:MAX_COUNT_LABEL_CHARS]!r}"
        category, disposition, ground = c.get("category"), c.get("disposition"), c.get("ground")
        if set(c) - {"count_label", "category", "disposition", "ground", "quote", "offset"} or len(c["count_label"]) > 2 * MAX_COUNT_LABEL_CHARS:
            notes.append(f"{where} dropped: unexpected fields or an overlong label")
        elif not isinstance(category, str) or category not in CATEGORIES:
            notes.append(f"{where} dropped: unknown kind of claim")
        elif (not isinstance(disposition, str) or not isinstance(ground, str) or disposition not in DISPOSITIONS
              or (disposition == "dismissed" and ground not in DISMISSAL_GROUNDS)
              or (disposition == "survived" and ground not in SURVIVOR_NOTES)
              or (disposition in BY_SOURCE and ground != "anti_reliance")
              or (disposition in ("partial", "other") and ground != "none")):
            # The count exists and has a kind, but its ruling cannot be used. It still counts as a
            # count of that kind, so it cannot be dropped to leave "exactly one".
            notes.append(f"{where}: its disposition and ground do not fit together; the ruling is not used")
            kept.append({"count_label": c["count_label"], "category": category, "disposition": UNUSABLE_LABEL, "ground": None,
                         "quote": "", "pinned": False})
        else:
            pinned = quote_in(case.analysis, c.get("quote"))
            if not pinned:
                notes.append(f"{where}: its quote is not in the ANALYSIS region (or is under {MIN_QUOTE_CHARS} characters); "
                             "it can still disagree with other labelers but does not count toward agreement")
            kept.append({"count_label": c["count_label"], "category": category, "disposition": disposition, "ground": ground,
                         "quote": c["quote"] if pinned else "", "pinned": pinned})
    return [], {"claims": kept}, notes


# ----------------------------------------------------------------------------- models and consensus


def load_models(path: Path) -> tuple[dict[str, dict[str, Any]], int, list[str]]:
    """Model registry. Everything in it is the operator's statement; the kit checks only its form."""
    problems: list[str] = []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        return {}, 0, [f"cannot read the model registry: {type(exc).__name__}"]
    if not isinstance(doc, dict) or not isinstance(doc.get("models"), dict):
        return {}, 0, ["the model registry must be an object with a 'models' object"]
    buffer_days = doc.get("cutoff_buffer_days")
    if type(buffer_days) is not int or not 0 <= buffer_days <= 3650:
        problems.append("cutoff_buffer_days must be a whole number of days between 0 and 3650")
        buffer_days = 0
    models: dict[str, dict[str, Any]] = {}
    for label, meta in doc["models"].items():
        key = normalize_name(label)
        if key in models:
            problems.append(f"model {label!r} is listed twice")
        if not isinstance(meta, dict) or not isinstance(meta.get("family"), str) or not meta["family"].strip():
            problems.append(f"model {label!r} needs a family")
            continue
        command = meta.get("command")
        if not (isinstance(command, list) and command and all(isinstance(part, str) for part in command)):
            problems.append(f"model {label!r} needs the command that runs it, as a list of words")
            continue
        cutoff, source = meta.get("training_cutoff"), meta.get("cutoff_source")
        if cutoff is not None and not is_iso_date(cutoff):
            problems.append(f"model {label!r}: training_cutoff must be null or a real date")
            cutoff = None
        if cutoff is not None and not (isinstance(source, str) and source.startswith("http")):
            problems.append(f"model {label!r}: a cutoff needs cutoff_source, the vendor page it was read from")
            cutoff = None
        if "formalizer" in meta and type(meta["formalizer"]) is not bool:
            problems.append(f"model {label!r}: formalizer must be true or false")
        family = normalize_name(meta["family"])
        if not re.fullmatch(r"[a-z0-9_-]+", family):
            problems.append(f"model {label!r}: family must be one word naming the vendor")
            continue
        if meta.get("tools") not in (None, "none") and not isinstance(meta.get("tools"), str):
            problems.append(f"model {label!r}: tools must be text, such as \"none\"")
            continue
        models[key] = {"family": family, "training_cutoff": cutoff, "cutoff_source": source, "command": command,
                       "tools": meta.get("tools"), "formalizer": meta.get("formalizer") is True}
    return models, buffer_days, problems


def _label_key(label: dict[str, Any]) -> tuple[str, str | None]:
    """What labelers must agree on: the disposition, and for a dismissal its ground."""
    return (label["disposition"], label["ground"] if label["disposition"] in ("dismissed",) + BY_SOURCE else None)


def _marker(kind: str) -> dict[str, Any]:
    return {"disposition": kind, "ground": None, "quote": "", "model": None, "pinned": False, "count_label": None}


def labels_by_kind(labelings: dict[str, list[dict[str, Any]]], models: dict[str, dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """For each scored kind of claim, one entry per labeler family.

    A family's entry is its label for the one count it found of that kind, or a marker: NO_COUNT if
    it found none, SEVERAL_COUNTS if it found more than one, UNUSABLE_LABEL if its ruling for that one
    count was malformed, FAMILY_DISAGREES if its models differ.
    A marker can never agree with anything. Kinds of which no family found any count are left out.
    """
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for kind in sorted(SCORED_CATEGORIES):
        slot: dict[str, dict[str, Any]] = {}
        for model in sorted(labelings):
            family = models[model]["family"]
            mine = [c for c in labelings[model] if c["category"] == kind]
            if len(mine) == 1 and mine[0]["disposition"] == UNUSABLE_LABEL:
                entry = dict(_marker(UNUSABLE_LABEL), count_label=mine[0]["count_label"])
            elif len(mine) == 1:
                c = mine[0]
                entry = {"disposition": c["disposition"], "ground": c["ground"], "quote": c["quote"], "model": model,
                         "pinned": c.get("pinned", True), "count_label": c["count_label"]}
            else:
                entry = _marker(SEVERAL_COUNTS if mine else NO_COUNT)
            if family not in slot:
                slot[family] = entry
            elif slot[family]["disposition"] == FAMILY_DISAGREES or _label_key(slot[family]) != _label_key(entry):
                slot[family] = _marker(FAMILY_DISAGREES)
            else:
                if slot[family]["ground"] != entry["ground"]:
                    slot[family] = dict(slot[family], ground="unclear")  # survivors: same result, different note
                if entry["pinned"] and not slot[family]["pinned"]:
                    slot[family] = dict(slot[family], pinned=True, quote=entry["quote"], model=model)
        if any(e["disposition"] != NO_COUNT for e in slot.values()):
            out[kind] = slot
    return out


def label_consensus(labels_by_family: dict[str, dict[str, Any]], exclude_family: str | None) -> dict[str, Any]:
    """The ruling that at least two families, other than `exclude_family`, agree on, with none of
    them dissenting. A formalizer's own family never contributes to the labels it is scored against.
    A family that found no count of this kind, or several, or whose models differ, is a dissent."""
    others = {f: lab for f, lab in labels_by_family.items() if f != exclude_family}
    out = {"confirmed": False, "disposition": None, "ground": None, "survivor_note": None, "families": sorted(others),
           "why_not": None}
    # Whether there is exactly one count of this kind is a question about the case, not about the
    # ruling, so on that every family is heard, the formalizer's own included.
    for marker in _IDENTITY_MARKERS:
        if any(lab["disposition"] == marker for lab in labels_by_family.values()):
            return dict(out, why_not=_MARKER_REASONS[marker])
    for marker, reason in _MARKER_REASONS.items():
        if any(lab["disposition"] == marker for lab in others.values()):
            return dict(out, why_not=reason)
    numbered = {normalize_count(lab["count_label"]) for lab in labels_by_family.values()
                if lab.get("count_label") and _NUMBERED_COUNT.fullmatch(normalize_count(lab["count_label"]))}
    if len(numbered) > 1:
        return dict(out, why_not="labelers point to different counts")
    backed = sum(1 for lab in others.values() if lab.get("pinned", True))
    keys = {_label_key(lab) for lab in others.values()}
    if len(keys) > 1:
        dispositions = {k[0] for k in keys}
        return dict(out, why_not="labelers disagree on the disposition" if len(dispositions) > 1 else "labelers disagree on the ground")
    if not keys or backed < 2:
        return dict(out, why_not="fewer than two other families labelled a count of this kind with a quote from the text")
    disposition, ground = next(iter(keys))
    note = None
    if disposition == "survived":
        notes = {lab["ground"] for lab in others.values()}
        note = notes.pop() if len(notes) == 1 else "unclear"
    return dict(out, confirmed=True, disposition=disposition, ground=ground, survivor_note=note)
