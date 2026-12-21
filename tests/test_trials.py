"""No live model servers or generated programs run in these tests."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from azad.problems import PROBLEMS
from azad.trials import _chat, generate, validate_config


PROBLEM = PROBLEMS["sort"]
LOCAL = {
    "endpoint": "http://127.0.0.1:8000/v1/chat/completions",
    "api_key_env": None,
    "models": ["test-model"], "tracks": ["free"], "attempts": 1,
}
FREE = {"language": "Python", "stack": "Python 3", "description": "Use sorted.",
        "files": {"run.sh": "exec python3 solver.py", "solver.py": "print([])"}}


def completion(content):
    if not isinstance(content, str):
        content = json.dumps(content)
    return {"model": "test-version", "choices": [{"message": {"content": content}}]}


class ModelTrials(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "data"
        mock = patch("azad.trials._chat")
        self.chat = mock.start()
        self.addCleanup(mock.stop)
        self.feedback = Mock(return_value={"status": "passed", "passed": 3, "total": 3,
                                           "build_ms": 2.5, "peak_bytes": 200,
                                           "wall_ns": 103, "private": "must-stay-secret"})

    def test_balanced_trials_and_private_feedback(self):
        config = {**LOCAL, "models": ["test/one", "test/two"], "attempts": 2,
                  "toolchains": "Example toolchain 1",
                  "seed": 10, "trials": 3}
        self.chat.return_value = completion(FREE)
        jobs = generate(config, PROBLEM, self.directory, self.feedback)
        self.assertEqual(len(jobs), 6)
        self.assertEqual(len({job["id"] for job in jobs}), 6)
        self.assertEqual(self.chat.call_count, 12)
        self.assertEqual(self.feedback.call_count, 12)
        for i, job in enumerate(jobs):
            self.assertEqual(job["path"].name, "package")
            self.assertEqual(job["path"].parent.name, "attempt-002")
            info = json.loads((job["path"].parent / "attempt.json").read_text())
            self.assertEqual(info["status"], "generated")
            self.assertTrue(info["selected"])
            self.assertEqual(info["feedback"]["wall_ns"], 103)
            first, second = [call.args[2] for call in self.chat.call_args_list[2*i:2*i+2]]
            self.assertEqual(info["request_sha256"], hashlib.sha256(second).hexdigest())
            self.assertEqual(json.loads(first)["model"], job["model"])
            self.assertIn(b"Example toolchain 1", first)
            self.assertEqual(len(json.loads(first)["messages"]), 1)
            self.assertEqual(len(json.loads(second)["messages"]), 3)
            self.assertNotIn(b"must-stay-secret", second)
        again = generate(config, PROBLEM, self.directory / "rerun", self.feedback)
        self.assertEqual([x["id"] for x in jobs], [x["id"] for x in again])
        with self.assertRaises(ValueError):
            generate(config, PROBLEM, self.directory, self.feedback)

    def test_matched_only_accepts_prescribed_source(self):
        for track, name, run in [
            ("matched-cpp", "main.cpp", "exec ./solver"),
            ("matched-python", "main.py", "exec python3 -I -u main.py"),
        ]:
            good = {"description": "v1", "files": {name: "placeholder"}}
            bad = {"description": "v2", "files": {name: "x", "build.sh": "echo custom"}}
            self.chat.side_effect = [completion(bad), completion(good)]
            job, = generate({**LOCAL, "tracks": [track], "attempts": 2}, PROBLEM,
                            self.directory / track, self.feedback)
            path = job["path"]
            self.assertEqual((path / "run.sh").read_text().strip(), run)
            if track == "matched-cpp":
                self.assertIn("g++ -std=c++17 -O3", (path / "build.sh").read_text())
            else:
                self.assertFalse((path / "build.sh").exists())
            self.assertEqual((path / name).read_text(), "placeholder")
        self.assertEqual(self.feedback.call_count, 2)

    def test_reject_bad_last_attempt_without_fallback(self):
        for i, payload in enumerate([
            {**FREE, "files": {"../bad": "a", "run.sh": "b"}},
            {**FREE, "files": {"metadata.json": "a", "run.sh": "b"}},
            {**FREE, "files": {"run.sh": "a" * (513 * 1024)}},
            {**FREE, "files": {"run.sh": 2}},
            {**FREE, "files": {"run.sh": "\udfff"}},
            '{"files": {}, "files": {}}',
            "markdown text",
        ]):
            self.chat.side_effect = [completion(FREE), completion(payload)]
            job, = generate({**LOCAL, "attempts": 2}, PROBLEM, self.directory / str(i),
                            self.feedback)
            self.assertEqual(job["status"], "invalid_package")
            self.assertIsNone(job["path"])
        self.assertEqual(self.feedback.call_count, 7)

    @patch("azad.trials.urllib.request.build_opener")
    def test_malformed_responses(self, opener):
        # Exercise urllib response parsing without creating a socket.
        self.chat.side_effect = _chat
        reply = opener.return_value.open.return_value.__enter__.return_value
        for i, data in enumerate([
            b"\xff", b"{malformed", b'{"x": NaN}', b'{"x": 1e999}',
            json.dumps(completion("\ud800")).encode(),
        ]):
            reply.read.return_value = data
            job, = generate(LOCAL, PROBLEM, self.directory / str(i), self.feedback)
            self.assertEqual(job["status"], "invalid_response")
        self.feedback.assert_not_called()

    def test_bad_provider_replies_consume_attempts(self):
        self.chat.side_effect = [TimeoutError(), {"choices": []}]
        job, = generate({**LOCAL, "attempts": 2}, PROBLEM, self.directory, self.feedback)
        self.assertEqual(job["status"], "invalid_response")
        self.assertEqual(self.chat.call_count, 2)
        self.feedback.assert_not_called()
        info = self.directory / job["id"] / "attempt-001" / "attempt.json"
        self.assertEqual(json.loads(info.read_text())["status"], "transport_error")

    def test_invalid_configs_fail_before_calls(self):
        for change in [{"trials": 0}, {"attempts": -1}, {"seed": True}, {"models": []},
                       {"models": ["a", "a"]}, {"tracks": ["matched"]},
                       {"toolchains": ["python"]},
                       {"api_key": "never"}, {"endpoint": "http://external.test/run"},
                       {"endpoint": "https://external.test/run", "api_key_env": None},
                       {"endpoint": "https://secret@external.test/run"},
                       {"endpoint": "https://external.test/run?key=secret"}]:
            with self.assertRaises(ValueError):
                validate_config({**LOCAL, **change})
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            generate({**LOCAL, "api_key_env": "AZAD_API_KEY"}, PROBLEM,
                     self.directory, self.feedback)
        self.chat.assert_not_called()
        self.assertFalse(self.directory.exists())

    def test_api_secret_never_saved(self):
        self.chat.return_value = completion(FREE)
        with patch.dict(os.environ, {"TEST_KEY": "redacted-secret"}):
            generate({**LOCAL, "api_key_env": "TEST_KEY"}, PROBLEM,
                     self.directory, self.feedback)
        self.assertEqual(self.chat.call_args.args[1], "redacted-secret")
        for file in self.directory.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"redacted-secret", file.read_bytes())
