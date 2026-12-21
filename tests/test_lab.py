"""Run with AZAD_TEST_IMAGE set to a locally available digest with Python 3 and g++."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from azad.archive import replay
from azad.cli import main
from azad.execution import FIXTURES


def _offline_response(endpoint, key, request, timeout):
    """Return reviewed source through the same packaging contract as model responses."""
    msg = json.loads(request)["messages"][0]["content"]
    free = "optionally build.sh" in msg
    cpp = "main.cpp" in msg
    source = "main.cpp" if cpp else "main.py"
    solution = FIXTURES / "sort" / ("cpp-sort" if cpp else "py-sort")
    files = {source: (solution / source).read_text()}
    package = {"description": "Offline lab test", "files": files}
    if free:
        package.update(language="Python", stack="python3")
        # The runtime must see the build result but never the build worker's /tmp.
        checks = """
test "$(id -u)" != 0
test ! -e /var/run/docker.sock
test ! -e /sys/class/net/eth0
test -z "$AZAD_TEST_SENTINEL"
"""
        files["build.sh"] = "set -e\n" + checks + "\ntouch built /tmp/only-during-build\n"
        files["run.sh"] = ("set -e\n" + checks + "\ntest -f built\ntest ! -e /tmp/only-during-build\n"
                           "exec python3 -I main.py\n")
    return {"choices": [{"message": {"content": json.dumps(package)}}]}


@unittest.skipUnless(os.getenv("AZAD_TEST_IMAGE"), "needs a dedicated Docker/runsc worker with a pinned image")
class LabTests(unittest.TestCase):
    def test_three_tracks_with_real_worker_and_offline_provider(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.json"
            cfg.write_text(json.dumps({
                "models": ["offline-fixture"], "attempts": 1,
                "endpoint": "http://127.0.0.1:8000/v1/chat/completions", "api_key_env": None,
            }))
            with patch("azad.trials._chat", side_effect=_offline_response) as chat, \
                    patch.dict(os.environ, {"AZAD_TEST_SENTINEL": "test"}):
                rc = main(["experiment", "sort", "--config", str(cfg), "--image", os.environ["AZAD_TEST_IMAGE"],
                           "--out", str(root / "run"), "--sizes", "8", "--samples", "1",
                           "--warmups", "1", "--repeats", "1", "--allow-model-calls"])
            self.assertEqual(rc, 0)
            self.assertEqual(chat.call_count, 3)
            for name in ("free", "matched-cpp", "matched-python"):
                result = replay(root / "run" / name)
                self.assertEqual(result["model_outcomes"]["offline-fixture"]["passed"], 1)
                self.assertEqual(len(result["rows"]), 2)
                self.assertEqual(result["worker"]["runtime"], "runsc")
                self.assertIsNone(result["rows"][0]["cycles"])
