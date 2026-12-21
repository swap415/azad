import unittest
from html.parser import HTMLParser

from azad.analysis import analyze, compare
from azad.report import render


def experiment():
    rows = [
        {"mode": mode, "case_id": str(n), "bucket": str(n), "repeat": 0,
         "solution": sid, "wall_ns": n * cost * multiplier, "peak_bytes": 2**20,
         "cycles": None, "instructions": None, "energy_uj": None}
        for mode, multiplier in (("cold", 10), ("warm", 1))
        for sid, cost in (("cpp", 20), ("py", 40))
        for n in (10, 100, 1000)
    ]
    return {
        "run_id": "demo", "track": "free", "problem": "two-sum", "problem_version": "1",
        "solutions": {
            "cpp": {"model": "A", "language": "C++", "stack": "g++ · 17 · -O3", "status": "passed",
                    "build_script": "g++ -O3 main.cpp", "run_script": "exec ./a.out", "build_ms": 876},
            "py": {"model": "B", "language": "Python", "stack": "CPython", "status": "passed"},
            "broken": {"model": "B", "language": "Python", "status": "wrong_answer"},
        },
        "host": {"cpu": "Benchmark CPU"},
        "config": {"sizes": [10, 100, 1000], "samples": 1, "repeats": 1, "warmups": 1, "seed": 0},
        "rows": rows,
        "analysis": analyze(rows, policies=[
            {"name": "Budget", "mode": "warm", "limits": {"cycles": 1000}}
        ]),
        "comparisons": [compare(rows, "py", "cpp")],
    }


class TagAudit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


class ReportTests(unittest.TestCase):
    def test_full_experiment(self):
        report = render(experiment())
        for snippet in ("Two Sum", "Cold", "Warm", "Budget", "excluded", "wrong_answer", "2 / 3 passed",
                        "g++ -O3 main.cpp", "2.00×", "95% CI", "Unavailable", "Time by input size",
                        "CPython", "Benchmark CPU"):
            self.assertIn(snippet, report)
        self.assertEqual(report.count("<circle "), 12)

    def test_markup_never_contains_executable_experiment_data(self):
        result = experiment()
        bad = '''"></style><script>alert(0)</script><img onerror="alert(1)" src="https://invalid/">'''
        result["solutions"]["py"].update(model=bad, stack=bad, run_script=bad, digest=bad)
        result["host"]["cpu"] = bad
        result["config"]["sizes"] = [bad]
        result["run_id"] = bad
        result["comparisons"][0]["candidate"] = bad
        result["analysis"]["policies"][bad] = {"excluded": {bad: [bad]}}
        result["analysis"]["modes"]["cold"]["leaderboard"][0]["solution"] = bad
        result["rows"][0].update(bucket=bad, solution=bad)
        html = render(result)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn(bad, html)
        parser = TagAudit()
        parser.feed(html)
        for tag, attrs in parser.elements:
            self.assertNotIn(tag, ("script", "img", "iframe", "object", "link"))
            self.assertFalse(any(k.startswith("on") for k in attrs))
            self.assertTrue(attrs.get("href", "#").startswith("#"))
        ids = [attrs["id"] for _, attrs in parser.elements if "id" in attrs]
        self.assertEqual(len(set(ids)), len(ids))

    def test_empty_or_failed_pool(self):
        self.assertIn("No ratings available", render({}))
        html = render({"config": None, "analysis": {"modes": {"warm": None}}, "rows": None,
                       "solutions": {"program": {"status": "timeout", "model": None}}})
        self.assertIn("No eligible solutions", html)
        self.assertIn("timeout", html)
        self.assertNotIn("None", html)

    def test_alias_outcomes_and_counter_scope(self):
        result = experiment()
        result["solutions"]["third"] = {"status": "duplicate", "alias_of": "broken"}
        result["solutions"]["fourth"] = {"status": "duplicate", "alias_of": "cpp"}
        result["worker"] = {"peak_scope": "VmHWM"}
        result["model_outcomes"] = {"A": {"trials": 2, "passed": 2}}
        for row in result["rows"]:
            row["instructions"] = 8500
        doc = render(result)
        for text in ("3 / 5 passed", "third (wrong_answer)", "fourth → cpp", "VmHWM", "Trial outcomes", "8,500"):
            self.assertIn(text, doc)

    def test_comparison_evidence_and_prediction(self):
        result = experiment()
        result["comparisons"][0]["evidence"] = "controlled -O0 to -O3"
        result["forecast"] = {
            "status": "ok", "train_cases": 8, "test_cases": 2,
            "modes": {"warm": {"outcomes": 4, "ties": 2, "brier": {"elo": .125}}},
        }
        doc = render(result)
        for text in ("controlled -O0 to -O3", "8 training cases", "0.1250", "Brier"):
            self.assertIn(text, doc)
        result["forecast"] = {"status": "insufficient"}
        self.assertNotIn("Held-out prediction", render(result))


if __name__ == "__main__":
    unittest.main()
