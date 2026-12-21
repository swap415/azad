from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from azad.archive import replay
from azad.benchmark import Design, evaluate, fixtures
from azad.cli import main
from azad.execution import FixtureWorker, WorkerError
from azad.problems import PROBLEMS
import os

ROOT = Path(__file__).parent.parent


def cli(*args, stdin=""):
    out = StringIO()
    with redirect_stdout(out), redirect_stderr(out), patch("sys.stdin", StringIO(stdin)):
        return main(list(map(str, args))), out.getvalue()


class OperatorTests(TestCase):
    def test_generate_and_verify(self):
        rc, text = cli("workload", "two-sum", "--sizes", "2,8", "--samples", 3)
        self.assertEqual(rc, 0)
        items = [json.loads(t) for t in text.splitlines()]
        self.assertEqual(len(items), 6)
        for item in items:
            item["output"] = PROBLEMS["two-sum"].reference(item["input"])[::-1]
        rc, out = cli("verify", "two-sum", stdin="\n".join(map(json.dumps, items)))
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("accepted"), len(items))
        rc, out = cli("verify", "sort",
                      stdin='{"input":{"nums":[4,1]},"output":[4,1]}\n{"input":{}}')
        self.assertEqual(rc, 1)
        self.assertIn("invalid_input", out)
        self.assertIn("wrong_answer", out)
        self.assertEqual(cli("verify", "sort", stdin="")[0], 2)

    def test_campaign_safe_by_default(self):
        base = ("experiment", "sort", "--config", ROOT / "examples/experiment.json")
        with patch("azad.cli.generate") as generate, patch("azad.cli.preflight") as preflight:
            rc, preview = cli(*base)
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(preview)["preview"])
            self.assertEqual(cli(*base, "--allow-model-calls")[0], 2)
            self.assertEqual(cli(*base, "--allow-model-calls", "--image", "latest")[0], 2)
            preflight.assert_not_called()
            preflight.side_effect = WorkerError("unavailable")
            self.assertEqual(cli(*base, "--allow-model-calls", "--image", "test@sha256:" + "1"*64)[0], 2)
            generate.assert_not_called()

    def test_repeated_implementations_share_measurements(self):
        task = PROBLEMS["sort"]
        original = next(item for item in fixtures(task) if item["id"] == "py-sort")
        result = evaluate(task, Design((10,), 1, 1), FixtureWorker(min(os.sched_getaffinity(0)), {}),
                          [original, {**original, "id": "other", "model": "another author"}], "test")
        self.assertEqual(result["solutions"]["other"]["alias_of"], original["id"])
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(result["model_outcomes"]["another author"]["passed"], 1)

    def test_fixture_demo_replay_no_executable_or_network_access(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "demo"
            rc, log = cli("demo", "two-sum", "--out", run, "--sizes", "7", "--samples", 2,
                          "--repeats", 1, "--ablate", "--no-perf")
            self.assertEqual(rc, 0, log)
            data = json.loads((run / "results.json").read_text())
            self.assertEqual(len(data["rows"]), 16)
            self.assertEqual(len(data["comparisons"]), 2)
            self.assertEqual(data["forecast"]["status"], "ok")
            self.assertIn("py-hash", (run / "report.html").read_text())
            with patch("subprocess.Popen", side_effect=AssertionError("not offline")), \
                    patch("azad.trials._chat", side_effect=AssertionError("not offline")):
                rc, log = cli("replay", run, "--policies", ROOT / "examples/policies.json",
                              "--out", Path(tmp) / "scenario")
                self.assertEqual(rc, 0, log)
                self.assertIn("excluded", log)
                rc, text = cli("compare", run, "cpp-hash-o0", "cpp-hash")
                self.assertEqual(rc, 0)
                self.assertGreater(json.loads(text)["modes"]["warm"]["speedup"], 0)
                data["answers"][data["rows"][0]["answer"]] = [0, 0]
                (run / "results.json").write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "answer"):
                    replay(run)
