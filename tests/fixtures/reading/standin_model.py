"""Stand-in for a model in tests: prints a prepared answer for the step and item it is sent.

It is not a model and its answers were written by the test author. Usage:
    python3 standin_model.py <answers.json> <vendor>
answers.json holds {vendor: {"find": {item ref: answer}, "decide": {item ref: answer}}}. With no
prepared answer the command fails, as a model command can.
"""
import json
import pathlib
import re
import sys

prompt = sys.stdin.read()
step = "find" if prompt.startswith("You are pointing at passages.") else "decide"
ref = re.search(r"^Item (\S+)\.$", prompt, re.M).group(1)
answers = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
answer = answers.get(sys.argv[2], {}).get(step, {}).get(ref)
if answer is None:
    sys.exit(3)
sys.stdout.write(answer if isinstance(answer, str) else json.dumps(answer))
