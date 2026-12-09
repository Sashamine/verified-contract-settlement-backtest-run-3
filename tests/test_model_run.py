"""Tests for the recorded model-run harness. No real model is called."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import harness.model_run as mr
from harness.model_run import load_response, main, run_model, verify_record

ECHO_UPPER = [sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"]


class TestModelRun(unittest.TestCase):
    def test_run_is_recorded_and_verifiable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = run_model("hello", "echo", ECHO_UPPER, out, purpose="smoke",
                             meta={"version": "test-1", "tools": "none"})
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(record["ok"])
            self.assertEqual(record["response"].strip(), "HELLO")
            self.assertEqual(record["prompt_sha256"], hashlib.sha256(b"hello").hexdigest())
            self.assertEqual(record["meta"], {"version": "test-1", "tools": "none"})
            self.assertFalse(record["response_decoding_lossy"])
            self.assertEqual(verify_record(path), [])
            self.assertEqual(load_response(path).strip(), "HELLO")

    def test_careless_edits_are_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            record = json.loads(run_model("hello", "echo", ECHO_UPPER, out).read_text(encoding="utf-8"))
            for field, value in (("response", "HELLO, EDITED"), ("prompt", "other"), ("model_label", "other"),
                                 ("meta", {"version": "better"})):
                bad = out / f"tampered-{field}.json"
                bad.write_text(json.dumps(dict(record, **{field: value})), encoding="utf-8")
                self.assertTrue(verify_record(bad), field)
                with self.assertRaises(ValueError):
                    load_response(bad)
            for name, text in (("garbage.json", "not json"), ("list.json", "[1, 2]"), ("empty.json", "{}")):
                (out / name).write_text(text, encoding="utf-8")
                self.assertTrue(verify_record(out / name), name)

    def test_hashes_are_not_proof_against_deliberate_rewriting(self) -> None:
        """Documented limit: someone who recomputes the hashes produces a record that verifies."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            path = run_model("hello", "echo", ECHO_UPPER, out)
            record = json.loads(path.read_text(encoding="utf-8"))
            record["response"] = "A DIFFERENT ANSWER"
            record["response_sha256"] = mr.sha256_text(record["response"])
            record["record_sha256"] = mr._record_sha256(record)
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(verify_record(path), [])

    def test_failed_runs_are_recorded_and_never_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            missing = run_model("p", "m", ["/no/such/model-command"], out)
            nonzero = run_model("p", "n", [sys.executable, "-c", "import sys; sys.exit(3)"], out)
            again = run_model("p", "m", ["/no/such/model-command"], out)
            self.assertEqual(len({missing, nonzero, again}), 3)  # a rerun never overwrites an earlier record
            self.assertEqual(len(list(out.glob("*.json"))), 3)
            for path in (missing, nonzero):
                self.assertFalse(json.loads(path.read_text(encoding="utf-8"))["ok"])
                self.assertEqual(verify_record(path), [])  # an intact record of a failed run
                with self.assertRaises(ValueError):
                    load_response(path)
            with self.assertRaises(ValueError):
                run_model("p", "m", [], out)

    def test_output_that_is_not_utf8_is_still_recorded(self) -> None:
        raw = b"ok \xff\xfe end"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            command = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({raw!r})"]
            path = run_model("p", "bytes", command, out)
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(record["ok"])
            self.assertTrue(record["response_decoding_lossy"])
            self.assertTrue(record["response"].startswith("ok "))
            self.assertEqual(record["response_raw_bytes_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(verify_record(path), [])

    def test_command_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt = root / "prompt.txt"
            prompt.write_text("hello", encoding="utf-8")
            code = main(["run", "--model", "echo", "--prompt", str(prompt), "--out", str(root / "runs"),
                         "--meta", "version=test-1", "--", *ECHO_UPPER])
            self.assertEqual(code, 0)
            (record_path,) = (root / "runs").glob("*.json")
            self.assertEqual(json.loads(record_path.read_text(encoding="utf-8"))["meta"], {"version": "test-1"})
            self.assertEqual(main(["verify", str(record_path)]), 0)
            prompt.write_text("changed", encoding="utf-8")
            self.assertTrue(verify_record(record_path))  # the prompt file no longer matches what was sent
            failing = main(["run", "--model", "x", "--prompt", str(prompt), "--out", str(root / "runs"),
                            "--", sys.executable, "-c", "import sys; sys.exit(2)"])
            self.assertEqual(failing, 1)


if __name__ == "__main__":
    unittest.main()
