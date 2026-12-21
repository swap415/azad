"""Private run archives, cross-case auditing and offline replay."""
import hashlib
import json
from pathlib import Path

from .analysis import analyze, compare
from .execution import encode
from .problems import PROBLEMS
from .report import render


def write_json(path: Path, obj):
    with path.open("x", encoding="utf-8") as file:
        json.dump(obj, file, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        file.write("\n")


def save(result: dict, output: Path):
    """Write a private new snapshot. Never overwrite the evidence of an older run."""
    from .prediction import validate_forecast
    result["forecast"] = (validate_forecast(result["rows"], seed=result["config"]["seed"])
                          if result["rows"] else {"status": "insufficient"})
    write_json(output / "results.json", result)
    with (output / "report.html").open("x", encoding="utf-8") as html:
        html.write(render(result))


def replay(path: Path, policies=None) -> dict:
    """Verify case equivalence and reproduce summaries without executing any archive code."""
    result = json.loads((path / "results.json" if path.is_dir() else path).read_text())
    p = PROBLEMS[result["problem"]]
    cfg = result["config"]
    if result["format"] != 1 or p.version != result["problem_version"]:
        raise ValueError("unsupported run format or problem version")
    cases = p.generate(cfg["seed"], cfg["sizes"], cfg["samples"])
    corpus = [{"id": c.id, "bucket": c.bucket, "sha256": hashlib.sha256(encode(c.data)).hexdigest()}
              for c in cases]
    if result["workload"] != corpus or result["corpus_sha256"] != hashlib.sha256(encode(corpus)).hexdigest():
        raise ValueError("recorded workload differs from the curated generator")
    names = {s for s, v in result["solutions"].items() if v["status"] == "passed"}
    rows = result["rows"]
    expected = 2 * len(cases) * cfg["repeats"] * len(names)
    if len(rows) != expected:
        raise ValueError("incomplete trace")
    by_id = {c.id: c for c in cases}
    verified = set()
    for row in rows:
        case = by_id[row["case_id"]]
        if (row["solution"] not in names or row["mode"] not in ("cold", "warm")
                or row["bucket"] != case.bucket or not 0 <= row["repeat"] < cfg["repeats"]):
            raise ValueError("invalid observation")
        key = (case.id, row["answer"])
        if key not in verified:
            answer = result["answers"][row["answer"]]
            if hashlib.sha256(encode(answer)).hexdigest() != row["answer"] or not p.check(case.data, answer):
                raise ValueError("answer does not satisfy the recorded workload")
            verified.add(key)
    if rows:
        base = analyze(rows, policies=result["policies"], seed=cfg["seed"])
        if base != result["analysis"]:
            raise ValueError("the archived analysis differs from this implementation")
        if policies is not None:
            result["analysis"] = analyze(rows, policies=policies, seed=cfg["seed"])
            result["policies"] = policies
        result["comparisons"] = [
            {**compare(rows, result["solutions"][name]["parent"], name),
             "evidence": result["solutions"][name]["evidence"]}
            for name in sorted(names) if result["solutions"][name]["parent"] in names
        ]
    return result
