#!/usr/bin/env python3
"""Invariant I2 verifier: every CASES.json entry binds to a saved, hash-pinned Delaware opinion.

Checks (exit 0 only if all pass):
  * CASES.json has schema_version "1.0" and every entry passes PrecedentEntry.validate().
  * >= 5 distinct Delaware cases; every court is a Delaware court.
  * every source_file exists under cases/SOURCES/ and its SHA-256 equals source_sha256 and MANIFEST.json.
  * every verbatim_quote is an exact substring of the saved opinion text, in the right voice:
      - CAP case JSON: exact substring of casebody.opinions[].text where opinion.type == "dissent"
        for `dissent` entries and != "dissent" for holding/dicta/expressly_reserved entries.
      - court PDF: exact substring of the hash-pinned pdftotext sidecar after collapsing runs of
        whitespace (PDF line breaks); the sidecar is regenerated and compared when pdftotext is on PATH.
  * holding, dissent, and dicta/expressly_reserved voices are all represented; >= 5 holdings.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shared.schema import PrecedentEntry  # noqa: E402

CASES_PATH = ROOT / "cases" / "CASES.json"
SOURCES_DIR = ROOT / "cases" / "SOURCES"
MANIFEST_PATH = SOURCES_DIR / "MANIFEST.json"
REQUIRED_BARRED_CLAIMS = {
    "extra_contractual_fraud",
    "implied_covenant_override_express_right",
    "pre_signing_term_sheet_promise",
    "material_adverse_effect_excuse",
    "cause_repurchase_forfeiture",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def cap_opinion_texts(path: Path, voice: str) -> list[str]:
    opinions = json.loads(path.read_bytes())["casebody"]["opinions"]
    if voice == "dissent":
        return [o["text"] for o in opinions if o.get("type") == "dissent"]
    return [o["text"] for o in opinions if o.get("type") != "dissent"]


def check_pdf_sidecar(rec: dict, errs: list[str]) -> str | None:
    sidecar = ROOT / rec["text_sidecar"]
    if not sidecar.is_file():
        errs.append(f"missing PDF text sidecar {rec['text_sidecar']}")
        return None
    if sha256(sidecar) != rec["text_sidecar_sha256"]:
        errs.append(f"sidecar hash mismatch for {rec['text_sidecar']}")
    if shutil.which("pdftotext"):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.txt"
            subprocess.run(["pdftotext", "-enc", "UTF-8", str(ROOT / rec["source_file"]), str(out)], check=True)
            if collapse_ws(out.read_text(encoding="utf-8")) != collapse_ws(sidecar.read_text(encoding="utf-8")):
                errs.append(f"re-extracted text of {rec['source_file']} differs from saved sidecar")
    return sidecar.read_text(encoding="utf-8")


def main() -> int:
    errs: list[str] = []
    data = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0":
        errs.append("CASES.json schema_version must be '1.0'")
    manifest = {r["source_file"]: r for r in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["files"]}

    entries = [PrecedentEntry.from_dict(d) for d in data.get("entries", [])]
    ids = [e.entry_id for e in entries]
    if len(ids) != len(set(ids)):
        errs.append("duplicate entry_id values")

    for e in entries:
        errs.extend(e.validate())
        if "Delaware" not in e.court:
            errs.append(f"{e.entry_id}: non-Delaware court {e.court!r}")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", e.decision_date):
            errs.append(f"{e.entry_id}: decision_date must be YYYY-MM-DD")
        src = ROOT / e.source_file
        if not e.source_file.startswith("cases/SOURCES/") or not src.is_file():
            errs.append(f"{e.entry_id}: source_file missing: {e.source_file}")
            continue
        actual = sha256(src)
        if actual != e.source_sha256:
            errs.append(f"{e.entry_id}: sha256 mismatch ({actual} != {e.source_sha256})")
        rec = manifest.get(e.source_file)
        if rec is None:
            errs.append(f"{e.entry_id}: {e.source_file} not listed in MANIFEST.json")
            continue
        if rec["sha256"] != actual or rec["source_url"] != e.source_url:
            errs.append(f"{e.entry_id}: MANIFEST.json hash/url disagree with entry")

        if rec["format"] == "cap_case_json":
            texts = cap_opinion_texts(src, e.voice)
            if not any(e.verbatim_quote in t for t in texts):
                errs.append(f"{e.entry_id}: verbatim_quote not found in {e.voice!r}-voice opinion text")
        elif rec["format"] == "court_pdf":
            if e.voice == "dissent":
                errs.append(f"{e.entry_id}: dissent voice cannot be verified against a single-opinion PDF")
            text = check_pdf_sidecar(rec, errs)
            if text is not None and collapse_ws(e.verbatim_quote) not in collapse_ws(text):
                errs.append(f"{e.entry_id}: verbatim_quote not found in PDF text sidecar")
        else:
            errs.append(f"{e.entry_id}: unknown source format {rec['format']!r}")

    cases = {e.citation for e in entries}
    voices = [e.voice for e in entries]
    holdings = [e for e in entries if e.voice == "holding"]
    if len(cases) < 5:
        errs.append(f"need >= 5 distinct Delaware cases, found {len(cases)}")
    if len(entries) < 7:
        errs.append(f"need >= 7 entries, found {len(entries)}")
    if len(holdings) < 5:
        errs.append(f"need >= 5 holding entries, found {len(holdings)}")
    if "dissent" not in voices:
        errs.append("no dissent entry")
    if not {"dicta", "expressly_reserved"} & set(voices):
        errs.append("no dicta or expressly_reserved entry")
    barred_by_holdings = {ct for e in holdings for ct in e.bars_claim_types}
    missing = REQUIRED_BARRED_CLAIMS - barred_by_holdings
    if missing:
        errs.append(f"doctrinal bars not covered by any holding: {sorted(missing)}")
    for e in entries:
        if e.voice != "holding" and e.bars_claim_types:
            errs.append(f"{e.entry_id}: non-holding voice must not bar claims")

    if errs:
        print("FAIL: I2 source verification")
        for err in errs:
            print("  -", err)
        return 1
    counts = {v: voices.count(v) for v in sorted(set(voices))}
    print(f"PASS: I2 - {len(entries)} entries, {len(cases)} Delaware cases, {len(manifest)} hash-pinned sources, voices={counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
