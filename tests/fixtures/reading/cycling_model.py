"""Stand-in for a model in tests: like standin_model.py, but a prepared answer may be a list, and
each call for the same vendor, step and item takes the next one (cycling). Written by the test
author; not a model."""
import json
import pathlib
import re
import sys

prompt = sys.stdin.read()
step = "find" if prompt.startswith("You are pointing at passages.") else "decide"
ref = re.search(r"^Item (\S+)\.$", prompt, re.M).group(1)
answers_file = pathlib.Path(sys.argv[1])
vendor = sys.argv[2]
answer = json.loads(answers_file.read_text(encoding="utf-8")).get(vendor, {}).get(step, {}).get(ref)
if answer is None:
    sys.exit(3)
if isinstance(answer, list):
    counter = answers_file.with_name(f".count-{vendor}-{step}-{ref}")
    n = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(n + 1))
    answer = answer[n % len(answer)]
sys.stdout.write(answer if isinstance(answer, str) else json.dumps(answer))
