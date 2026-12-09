"""Stand-in for a model in tests: prints a prepared answer for the checklist it is sent.

It is not a model and its answers were written by the test author. Usage:
    python3 standin_model.py <folder holding contract.json and statements.json>
"""
import pathlib
import sys

prompt = sys.stdin.read()
role = "contract" if prompt.startswith("You are filling in a checklist about a contract.") else "statements"
sys.stdout.write((pathlib.Path(sys.argv[1]) / f"{role}.json").read_text(encoding="utf-8"))
