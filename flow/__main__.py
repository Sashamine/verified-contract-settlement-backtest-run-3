"""Command line for the flow.

    python3 -m flow check  <dispute folder>
    python3 -m flow prompt <contract|statements> <dispute folder>
    python3 -m flow read   <dispute folder> [--models a,b,c]
    python3 -m flow build  <dispute folder> [--lean /path/to/lean]

`read` sends both checklists to every listed model that has not read this dispute yet and records
each answer under <dispute folder>/runs. `build` calls no model: it writes OUTPUT.json and
REPORT.md from the recorded reads. Exit code 0 means a proposal or a clear "nothing to propose";
3 means a person has to settle something first; 4 means the dispute is outside what is covered or
too much is still open.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from flow.build import build
from flow.intake import ROLES, build_prompt, gather, load_dispute, load_models, read_runs, run_read
from flow.report import render

MODELS_PATH = Path(__file__).resolve().parent / "MODELS.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m flow")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "read", "build"):
        p = sub.add_parser(name)
        p.add_argument("folder", type=Path)
        p.add_argument("--models-file", type=Path, default=MODELS_PATH)
        if name == "read":
            p.add_argument("--models", default="")
        if name == "build":
            p.add_argument("--lean", default=None)
    p = sub.add_parser("prompt")
    p.add_argument("role", choices=ROLES)
    p.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    dispute, problems = load_dispute(args.folder)
    if dispute is None:
        print("\n".join(problems), file=sys.stderr)
        return 2
    if args.command == "prompt":
        sys.stdout.write(build_prompt(args.role, dispute))
        return 0
    models, model_problems = load_models(args.models_file)
    if model_problems:
        print("\n".join(model_problems), file=sys.stderr)
        return 2
    if args.command == "check":
        reads, notes = read_runs(dispute, models)
        for role in ROLES:
            print(f"{role}: read by {', '.join(sorted(reads[role])) or 'nobody yet'}")
        print("\n".join(notes))
        return 0
    if args.command == "read":
        wanted = [m for m in args.models.split(",") if m] or sorted(models)
        unknown = [m for m in wanted if m not in models]
        if unknown:
            print(f"not listed in {args.models_file.name}: {', '.join(unknown)}", file=sys.stderr)
            return 2
        reads, _ = read_runs(dispute, models)
        for model in wanted:
            for role in ROLES:
                done = reads[role].get(models[model]["family"])
                if done and done["model"] == model:
                    print(f"{model} has already read the {role}; its first read stands")
                    continue
                path = run_read(dispute, role, model, models)
                print(f"{model} {role}: recorded {path.name}")
        return 0
    output = build(dispute, gather(dispute, models), lean_bin=args.lean)
    (dispute.folder / "OUTPUT.json").write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (dispute.folder / "REPORT.md").write_text(render(output), encoding="utf-8")
    print(f"{output['status']}: wrote OUTPUT.json and REPORT.md in {dispute.folder}")
    return {"COMPLETE": 0, "NEEDS_REVIEW": 3}.get(output["status"], 4)


if __name__ == "__main__":
    sys.exit(main())
