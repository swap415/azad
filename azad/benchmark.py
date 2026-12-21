"""Balanced, replayable experiments on one problem and one toolchain policy."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from . import __version__
from .analysis import analyze, compare
from .execution import FIXTURES, Failure, WorkerError, encode, package
from .metrics import capabilities
from .problems import Problem


@dataclass(frozen=True)
class Design:
    sizes: tuple[int, ...] = (16, 256, 4096)
    samples: int = 3
    repeats: int = 3
    seed: int = 8721
    warmups: int = 3

    def __post_init__(self):
        if min(self.samples, self.repeats, self.warmups) < 1:
            raise ValueError("samples, repeats and warmups must be positive")
        if (not self.sizes or len(set(self.sizes)) != len(self.sizes)
                or any(not 2 <= n <= 100000 for n in self.sizes)):
            raise ValueError("sizes must be unique integers in [2, 100000]")


def fixtures(problem: Problem, *, ablate=False):
    entries = []
    for folder in sorted((FIXTURES / problem.slug).iterdir()):
        if folder.is_dir():
            metadata = json.loads((folder / "metadata.json").read_text())
            entries.append({"id": folder.name, "path": folder, "model": "Reviewed fixture",
                            "track": "demo", "parent": metadata.get("parent")})
            if ablate and folder.name.startswith("cpp-"):
                baseline = folder.name + "-o0"
                entries[-1].update(parent=baseline, evidence="controlled -O0 to -O3")
                entries.append({"id": baseline, "path": folder, "model": "Reviewed fixture",
                                "track": "demo", "ablate": True})
    return entries


def host_info():
    info = Path("/proc/cpuinfo").read_text().split("\n\n", 1)[0]
    cpu = dict((k.strip(), v.strip()) for line in info.splitlines() if ":" in line
               for k, v in [line.split(":", 1)])
    return {"cpu": cpu.get("model name", platform.machine()), "arch": platform.machine(),
            "kernel": platform.release(), "python": platform.python_version(),
            "allowed_cpus": sorted(os.sched_getaffinity(0)), "metrics": capabilities()}


def _checked(session, problem, data, evidence=None):
    output, stats = session.request(data)
    if not problem.check(data, output):
        raise Failure("wrong_answer")
    if evidence is not None:
        digest = hashlib.sha256(encode(output)).hexdigest()
        evidence.setdefault(digest, output)
        stats["answer"] = digest
    return stats


def _public(worker, problem, artifact, info):
    timings, peaks = [], []
    info.update(passed=0, total=len(problem.examples))
    with worker.open(artifact) as session:
        for case in problem.examples:
            stats = _checked(session, problem, case["input"])
            timings.append(stats["wall_ns"])
            if stats["peak_bytes"] is not None:
                peaks.append(stats["peak_bytes"])
            info["passed"] += 1
    info.update(wall_ns=median(timings), peak_bytes=max(peaks, default=None))


def _prepare(worker, problem, source, archive, target, info):
    start = perf_counter_ns()
    artifact = worker.build(source, archive, target)
    info["build_ms"] = (perf_counter_ns() - start) / 1e6
    if artifact.archive:
        info["artifact_sha256"] = hashlib.sha256(artifact.archive).hexdigest()
    _public(worker, problem, artifact, info)
    return artifact


def feedback(worker, problem, source: Path):
    """Only aggregate results from the declared examples can reach the model."""
    info = {}
    try:
        _, archive = package(source)
        with tempfile.TemporaryDirectory() as tmp:
            _prepare(worker, problem, source, archive, Path(tmp) / "code", info)
        info["status"] = "passed"
    except Failure as exc:
        info["status"] = str(exc)
    return info


def preflight(worker, problem, tracks):
    """Fail before any model calls if the toolchain or sandbox is unavailable."""
    for item in fixtures(problem):
        if item["id"].startswith("cpp-") and not {"free", "matched-cpp"}.intersection(tracks):
            continue
        if item["id"].startswith("py-") and not {"free", "matched-python"}.intersection(tracks):
            continue
        info = feedback(worker, problem, item["path"])
        if info["status"] != "passed":
            raise WorkerError(f"failed worker preflight for {item['id']}: {info['status']}")


def _warmups(problem, design, cases):
    # Different seeds alone don't exclude overlap for small structured cases.
    used = {hashlib.sha256(encode(c.data)).digest() for c in cases}
    size = [max(design.sizes)]
    remaining = design.warmups
    for offset in range(1, remaining + 2):
        for case in problem.generate(design.seed + offset, size, remaining if offset == 1 else 1):
            key = hashlib.sha256(encode(case.data)).digest()
            if key not in used:
                yield case
                used.add(key)
                remaining -= 1
                if not remaining:
                    return
    raise WorkerError("unable to generate disjoint warm-ups")


def _measure(problem, design, cases, worker, artifacts, solutions, evidence):
    rng = random.Random(design.seed)
    warmup = list(_warmups(problem, design, cases))
    rows = []
    for repeat in range(design.repeats):
        order = list(cases)
        rng.shuffle(order)
        # Each repetition uses a new persistent process. No previous scored input is
        # intentionally replayed within that process, even for the same workload size.
        batches = [("cold", [case]) for case in order] + [("warm", order)]
        rng.shuffle(batches)
        for mode, batch in batches:
            ids = sorted(artifacts)
            rng.shuffle(ids)
            for name in ids:
                info = solutions[name]
                try:
                    with worker.open(artifacts[name]) as session:
                        if mode == "warm":
                            for case in warmup:
                                _checked(session, problem, case.data)
                        for case in batch:
                            stats = _checked(session, problem, case.data, evidence)
                            rows.append(dict(solution=name, mode=mode, repeat=repeat,
                                             case_id=case.id, bucket=case.bucket, **stats))
                            info["verified_observations"] += 1
                except Failure as exc:
                    info.update(status=str(exc), failure_mode=mode)
                    del artifacts[name]
    # A single bad request excludes the entire trace, in both modes.
    return [row for row in rows if row["solution"] in artifacts]


def _descriptor(worker):
    meta = {"runtime": worker.runtime, "image": worker.image, "cpu": worker.cpu,
            "counter_options": worker.options, "timeout_s": worker.timeout}
    if worker.image is None:
        versions = {}
        for tool in ["/usr/bin/g++", "/usr/bin/python3"]:
            if Path(tool).is_file():
                versions[tool] = subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
        meta.update(toolchains=versions, peak_scope="main process VmHWM through current response")
    elif worker.runtime == "runc":
        meta["peak_scope"] = "container cgroup memory.peak including artifact staging"
    else:
        meta["peak_scope"] = "unavailable"
    return meta


def evaluate(problem: Problem, design: Design, worker, entries, run_id: str, policies=None):
    """Accept internally generated trials or bundled fixtures in a single track."""
    tracks = {entry["track"] for entry in entries}
    if len(tracks) != 1 or len({e["id"] for e in entries}) != len(entries):
        raise ValueError("expected one nonempty track with distinct IDs")
    track = tracks.pop()
    if worker.image is None and track != "demo":
        raise WorkerError("generated programs require an isolated worker")
    cases = problem.generate(design.seed, list(design.sizes), design.samples)
    if len({case.id for case in cases}) != len(cases) or not all(
            problem.validate(case.data) for case in cases):
        raise WorkerError("invalid benchmark corpus")
    corpus = [{"id": c.id, "bucket": c.bucket,
               "sha256": hashlib.sha256(encode(c.data)).hexdigest()} for c in cases]
    result = {"format": 1, "version": __version__, "run_id": run_id, "problem": problem.slug,
              "problem_version": problem.version, "track": track, "config": vars(design),
              "worker": _descriptor(worker), "host": host_info(), "workload": corpus, "answers": {},
              "corpus_sha256": hashlib.sha256(encode(corpus)).hexdigest()}
    artifacts, solutions, unique = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix="azad-") as tmp:
        for i, entry in enumerate(entries):
            source, name = entry["path"], entry["id"]
            info = solutions[name] = {
                "model": entry["model"], "trial": entry.get("trial"), "parent": entry.get("parent"),
                "status": entry.get("status", "invalid_package"), "verified_observations": 0}
            if source is None:
                continue
            try:
                data, archive = package(source, ablate=entry.get("ablate", False))
                info.update(data)
                info["evidence"] = entry.get("evidence", "combined implementation change")
                digest = info["digest"]
                if digest in unique:
                    info.update(alias_of=unique[digest], status="duplicate")
                    continue
                unique[digest] = name
                artifacts[name] = _prepare(worker, problem, source, archive, Path(tmp) / str(i), info)
                info["status"] = "passed"
            except Failure as exc:
                info["status"] = str(exc)
        rows = _measure(problem, design, cases, worker, artifacts, solutions, result["answers"])

    summary = {}
    for info in solutions.values():
        stats = summary.setdefault(info["model"], {"trials": 0, "passed": 0})
        stats["trials"] += 1
        representative = solutions[info["alias_of"]] if "alias_of" in info else info
        stats["passed"] += int(representative["status"] == "passed")
    result.update(solutions=solutions, model_outcomes=summary, rows=rows, comparisons=[],
                  analysis={"modes": {}, "policies": {}, "method": {}}, policies=policies or [])
    if rows:
        expected = 2 * len(artifacts) * len(cases) * design.repeats
        if len(rows) != expected:
            raise WorkerError("incomplete observation matrix")
        result["analysis"] = analyze(rows, policies=policies, seed=design.seed)
        for name in sorted(artifacts):
            parent = solutions[name].get("parent")
            if parent in artifacts and parent != name:
                result["comparisons"].append({**compare(rows, parent, name),
                                              "evidence": solutions[name]["evidence"]})
    return result
