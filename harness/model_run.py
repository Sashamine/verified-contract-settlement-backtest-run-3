"""Recorded model runs.

Every benchmark number that depends on a model's output should come from a record made by this
module. A record holds the exact prompt, the exact command that was run, the response, hashes of
each, and whatever the operator notes about the model (version, settings, whether it had tools).

What a record gives you: the exact input and output of one run, in one place, so a later reader can
see what was asked and answered and can send the same prompt again. What it does not give you:

  * Proof against deliberate rewriting. The hashes are unkeyed. They catch accidental damage and
    careless edits, not someone who edits a record and recomputes them. Commit records to version
    control as they are made; the commit history is the real audit trail.
  * Repeatability. A model may answer differently next time, or be withdrawn. Record its version
    and settings with --meta so a difference can at least be explained.

The harness does not know any vendor's API. A model is whatever command reads a prompt on standard
input and writes its answer to standard output:

    python3 -m harness.model_run run --model gemini-4-neon --prompt prompt.txt --out runs/ -- <command...>
    python3 -m harness.model_run verify runs/<record>.json

`verify` checks that a stored record is internally consistent (its hashes match its contents, and
the prompt file, if still present, is the one that was sent). It does not call the model again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

HARNESS_VERSION = "1.0"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record_sha256(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "record_sha256"}
    return sha256_text(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def run_model(
    prompt: str,
    model_label: str,
    command: Sequence[str],
    out_dir: Path,
    prompt_path: str | None = None,
    purpose: str = "",
    timeout_s: int = 1800,
    meta: dict[str, str] | None = None,
) -> Path:
    """Send `prompt` to `command` on stdin, record everything, and return the record's path.

    A failed command (non-zero exit, timeout, or command not found) is still recorded, with
    `ok: false`, so failures and refusals are part of the evidence instead of being retried away.
    """
    if not command:
        raise ValueError("A model command is required")
    started = datetime.now(timezone.utc).isoformat()
    t0 = time.monotonic()
    raw_out = b""
    try:
        proc = subprocess.run(list(command), input=prompt.encode("utf-8"), capture_output=True, timeout=timeout_s)
        raw_out, stderr, exit_code, error = proc.stdout, proc.stderr.decode("utf-8", errors="replace"), proc.returncode, None
    except subprocess.TimeoutExpired:
        stderr, exit_code, error = "", None, f"timeout after {timeout_s}s"
    except OSError as exc:
        stderr, exit_code, error = "", None, f"{type(exc).__name__}: {exc}"
    # Output that is not valid UTF-8 is still recorded: decoded with replacement characters, with
    # the hash of the raw bytes kept so the loss is visible.
    response = raw_out.decode("utf-8", errors="replace")
    lossy = response.encode("utf-8") != raw_out
    record: dict[str, Any] = {
        "harness_version": HARNESS_VERSION,
        "model_label": model_label,
        "purpose": purpose,
        "command": list(command),
        "prompt_path": prompt_path,
        "prompt": prompt,
        "prompt_sha256": sha256_text(prompt),
        "response": response,
        "response_sha256": sha256_text(response),
        "response_raw_bytes_sha256": hashlib.sha256(raw_out).hexdigest(),
        "response_decoding_lossy": lossy,
        "meta": dict(meta or {}),
        "stderr_tail": stderr[-2000:],
        "exit_code": exit_code,
        "error": error,
        "ok": error is None and exit_code == 0,
        "started_at_utc": started,
        "duration_s": round(time.monotonic() - t0, 3),
    }
    record["record_sha256"] = _record_sha256(record)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = "".join(c for c in started if c.isdigit())[:20]
    stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in f"{model_label}__{record['prompt_sha256'][:12]}__{stamp}")
    text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
    for attempt in range(1000):
        path = out_dir / (f"{stem}.json" if attempt == 0 else f"{stem}_{attempt}.json")
        try:
            with open(path, "x", encoding="utf-8") as handle:  # never overwrite an earlier record
                handle.write(text)
            break
        except FileExistsError:
            continue
    else:
        raise OSError(f"could not find a free record name for {stem}")
    return path


def verify_record(path: Path, root: Path | None = None, check_prompt_file: bool = True) -> list[str]:
    """Check a stored record. Returns a list of problems; empty means it is intact.

    With `check_prompt_file` false the record is judged on its own contents only. A scorer should use
    that: the prompt file is scratch, and letting a later edit to it "damage" a finished record would
    let anyone retire a record without touching it.
    """
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"cannot read record: {exc}"]
    if not isinstance(record, dict):
        return ["record is not an object"]
    problems: list[str] = []
    for key in ("model_label", "command", "prompt", "prompt_sha256", "response", "response_sha256", "record_sha256"):
        if key not in record:
            problems.append(f"missing field {key}")
    if problems:
        return problems
    if not isinstance(record["prompt"], str) or not isinstance(record["response"], str):
        return ["prompt and response must be text"]
    if sha256_text(record["prompt"]) != record["prompt_sha256"]:
        problems.append("prompt does not match prompt_sha256")
    if sha256_text(record["response"]) != record["response_sha256"]:
        problems.append("response does not match response_sha256")
    if _record_sha256(record) != record["record_sha256"]:
        problems.append("record contents do not match record_sha256")
    prompt_path = record.get("prompt_path")
    if check_prompt_file and isinstance(prompt_path, str) and prompt_path:
        candidate = (root or Path.cwd()) / prompt_path
        if candidate.is_file() and candidate.read_text(encoding="utf-8") != record["prompt"]:
            problems.append(f"prompt file {prompt_path} has changed since the run")
    return problems


def load_response(path: Path, root: Path | None = None) -> str:
    """Return a record's response after verifying the record. Raises `ValueError` if it is not intact
    or the run failed, so a scorer cannot silently consume a damaged or failed run."""
    problems = verify_record(path, root)
    if problems:
        raise ValueError(f"{path}: " + "; ".join(problems))
    record = json.loads(path.read_text(encoding="utf-8"))
    if not record.get("ok"):
        raise ValueError(f"{path}: the recorded run failed ({record.get('error') or 'exit ' + str(record.get('exit_code'))})")
    return record["response"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a model command on a prompt and record everything.")
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run")
    run.add_argument("--model", required=True, help="label for the model, e.g. gemini-4-neon")
    run.add_argument("--prompt", required=True, help="path to the prompt text file")
    run.add_argument("--out", required=True, help="directory for the run record")
    run.add_argument("--purpose", default="")
    run.add_argument("--timeout", type=int, default=1800)
    run.add_argument("--meta", action="append", default=[], metavar="KEY=VALUE",
                     help="note about the model, repeatable: version, temperature, tools=none, ...")
    run.add_argument("command", nargs=argparse.REMAINDER, help="-- followed by the model command")
    ver = sub.add_parser("verify")
    ver.add_argument("records", nargs="+")
    args = parser.parse_args(argv)

    if args.action == "run":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        prompt_path = Path(args.prompt)
        meta = dict(item.split("=", 1) for item in args.meta if "=" in item)
        path = run_model(prompt_path.read_text(encoding="utf-8"), args.model, command, Path(args.out),
                         prompt_path=str(prompt_path), purpose=args.purpose, timeout_s=args.timeout, meta=meta)
        record = json.loads(path.read_text(encoding="utf-8"))
        print(f"{'OK' if record['ok'] else 'FAILED'} {path}")
        return 0 if record["ok"] else 1
    bad = 0
    for name in args.records:
        problems = verify_record(Path(name))
        print(f"{'OK' if not problems else 'BAD'} {name}" + ("" if not problems else ": " + "; ".join(problems)))
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
