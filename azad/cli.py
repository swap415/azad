"""Local operator interface. Experiment preview never launches a model or worker."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .analysis import analyze, compare
from .archive import replay, save, write_json
from .benchmark import Design, evaluate, feedback, fixtures, host_info, preflight
from .execution import FixtureWorker, ImageWorker, WorkerError
from .problems import PROBLEMS
from .trials import generate, validate_config


def _workload(p):
    p.add_argument("problem", choices=sorted(PROBLEMS))
    p.add_argument("--sizes", type=lambda v: tuple(map(int, v.split(","))), default=Design.sizes,
                   help="comma-separated input sizes (16,256,4096)")
    p.add_argument("--samples", type=int, default=Design.samples, help="instances per size")
    p.add_argument("--seed", type=int, default=Design.seed, help="private corpus seed")


def _run(p):
    _workload(p)
    p.add_argument("--repeats", type=int, default=Design.repeats)
    p.add_argument("--warmups", type=int, default=Design.warmups)
    p.add_argument("--cpu", type=int, help="pin to a logical CPU (default first allowed)")
    p.add_argument("--out", type=Path, help="a new private directory")
    p.add_argument("--policies", type=Path, help="JSON array of explicit scoring scenarios")
    p.add_argument("--no-perf", action="store_true", help="disable hardware counters")
    p.add_argument("--energy", action="store_true", help="measure package energy with RAPL")
    p.add_argument("--fp", action="store_true", help="count floating-point operations on supported CPUs")
    p.add_argument("--dram", action="store_true", help="measure system-wide DRAM traffic")


def parser():
    p = argparse.ArgumentParser(prog="azad", description="Compare programs on identical inputs")
    p.add_argument("--version", action="version", version=__version__)
    cmd = p.add_subparsers(dest="command", required=True)
    cmd.add_parser("doctor", help="check Linux and PMU support")
    info = cmd.add_parser("problems", help="list problems or show a statement")
    info.add_argument("problem", nargs="?", choices=sorted(PROBLEMS))
    _workload(cmd.add_parser("workload", help="emit a private workload in NDJSON"))
    check = cmd.add_parser("verify", help="check answers from NDJSON on stdin")
    check.add_argument("problem", choices=sorted(PROBLEMS))
    demo = cmd.add_parser("demo", help="benchmark bundled solutions")
    _run(demo)
    demo.add_argument("--ablate", action="store_true", help="compare C++ builds at -O0 and -O3")
    ex = cmd.add_parser("experiment", help="preview or run model trials")
    _run(ex)
    ex.add_argument("--config", type=Path, required=True)
    ex.add_argument("--image", help="local toolchain repository@sha256:digest")
    ex.add_argument("--runtime", choices=["runsc", "runc"], default="runsc",
                    help="runc is for a dedicated disposable lab worker only")
    ex.add_argument("--allow-model-calls", action="store_true", help="send potentially billable model requests")
    cp = cmd.add_parser("compare", help="compare two solutions from one run")
    cp.add_argument("archive", type=Path)
    cp.add_argument("base")
    cp.add_argument("candidate")
    rp = cmd.add_parser("replay", help="verify archived answers and recompute ratings")
    rp.add_argument("archive", type=Path)
    rp.add_argument("--policies", type=Path)
    rp.add_argument("--out", type=Path, help="write a new report directory")
    return p


def _json(obj):
    print(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2))


def _policies(args):
    if not args.policies:
        return []
    return json.loads(args.policies.read_text())


def _new(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    return path


def _print_result(result, path=None):
    print(f"{result['problem']}  ·  {result['track']}  ·  {len(result['rows'])} valid observations")
    for section in ("modes", "policies"):
        for mode, board in result["analysis"][section].items():
            print(f"\n{mode}   {'Elo':>14}   Mean time      Solution")
            for item in board["leaderboard"]:
                print(f"{item['elo']:20.1f}   {item['wall_ns'] / 1e6:8.3f} ms    {item['solution']}")
            for sid, reason in board["excluded"].items():
                print("  excluded", sid, reason)
    for name, sol in result["solutions"].items():
        if sol["status"] != "passed":
            print(f"  {name}  {sol['status']} {sol.get('alias_of', '')}")
    if not any(r["cycles"] is not None for r in result["rows"]):
        print("\nCPU cycle counts unavailable or disabled.")
    if path:
        print(f"Report  {path / 'report.html'}")


def _run_experiment(args, design, options, name, root, cpu, problem, policies):
    cfg = validate_config(json.loads(args.config.read_text()))
    count = len(cfg["models"]) * len(cfg["tracks"]) * cfg["trials"]
    calls = count * cfg["attempts"]
    worker = ImageWorker(args.image, cpu, options, args.runtime) if args.image else None
    _json({"models": cfg["models"], "tracks": cfg["tracks"], "sessions": count,
           "request_budget": calls, "max_completion_tokens": calls * cfg["max_tokens"],
           "scored_observations_per_passing_solution": (
               2 * len(design.sizes) * design.samples * design.repeats),
           "image": args.image, "runtime": args.runtime, "preview": not args.allow_model_calls})
    if not args.allow_model_calls:
        return 0
    if worker is None:
        raise ValueError("an experiment requires a digest-pinned worker image")
    if root.exists():
        raise ValueError(f"choose a new output directory: {root}")
    if cfg["api_key_env"] and not os.getenv(cfg["api_key_env"]):
        raise ValueError(f"missing {cfg['api_key_env']}")
    preflight(worker, problem, cfg["tracks"])
    _new(root)
    write_json(root / "design.json", {"problem": problem.slug, "version": problem.version,
                                     "workload": vars(design), "runtime": worker.runtime,
                                     "image": worker.image, "cpu": cpu, "options": options,
                                     "policies": policies, "trial_config": cfg})
    entries = generate(cfg, problem, root / "generation", lambda p: feedback(worker, problem, p))
    good = True
    for track in cfg["tracks"]:
        pool = [entry for entry in entries if entry["track"] == track]
        result = evaluate(problem, design, worker, pool, name, policies)
        path = _new(root / track)
        save(result, path)
        _print_result(result, path)
        good &= bool(result["rows"])
    return 0 if good else 1


def _benchmark(args):
    design = Design(args.sizes, args.samples, args.repeats, args.seed, args.warmups)
    allowed = os.sched_getaffinity(0)
    cpu = args.cpu if args.cpu is not None else min(allowed)
    if cpu not in allowed:
        raise ValueError(f"CPU must be one of {sorted(allowed)}")
    options = dict(enabled=not args.no_perf, energy=args.energy, fp=args.fp, dram=args.dram)
    if args.no_perf and any((args.energy, args.dram, args.fp)):
        raise ValueError("counter options conflict with --no-perf")
    policies = _policies(args)
    if not isinstance(policies, list):
        raise ValueError("expected a list of scoring policies")
    if policies:
        # Reject invalid scenarios before spending a model generation budget.
        probe = [dict(solution="check", mode=m, case_id=n, bucket=str(n), repeat=0, wall_ns=1)
                 for n in args.sizes for m in ("cold", "warm")]
        analyze(probe, policies=policies)
    name = f"{args.problem}-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    root = args.out or Path("runs") / name
    problem = PROBLEMS[args.problem]
    if args.command == "experiment":
        return _run_experiment(args, design, options, name, root, cpu, problem, policies)
    worker = FixtureWorker(cpu, options)
    _new(root)
    entries = fixtures(problem, ablate=args.ablate)
    result = evaluate(problem, design, worker, entries, name, policies)
    save(result, root)
    _print_result(result, root)
    return int(any(s["status"] != "passed" for s in result["solutions"].values()))


def _dispatch(args):
    if args.command == "doctor":
        _json({**host_info(), "fixture_tools": {k: shutil.which(k, path="/usr/bin:/bin")
                                                for k in ("sh", "python3", "g++")},
               "docker_cli": shutil.which("docker"), "kvm_device": Path("/dev/kvm").exists()})
    elif args.command == "problems":
        if args.problem:
            p = PROBLEMS[args.problem]
            _json({"problem": p.slug, "version": p.version, "statement": p.statement,
                   "examples": p.examples})
        else:
            for p in PROBLEMS.values():
                print(f"{p.slug}  v{p.version}  {p.statement}")
    elif args.command == "workload":
        problem = PROBLEMS[args.problem]
        for case in problem.generate(args.seed, list(args.sizes), args.samples):
            print(json.dumps({"problem": problem.slug, "version": problem.version, "id": case.id,
                              "bucket": case.bucket, "input": case.data}, separators=(",", ":")))
    elif args.command == "verify":
        p = PROBLEMS[args.problem]
        failed, count = False, 0
        for count, line in enumerate(sys.stdin, 1):
            item = json.loads(line)
            if not isinstance(item, dict) or item.get("problem", p.slug) != p.slug or (
                    item.get("version", p.version) != p.version or not p.validate(item.get("input"))):
                verdict = "invalid_input"
            elif p.check(item["input"], item.get("output")):
                verdict = "accepted"
            else:
                verdict = "wrong_answer"
            failed |= verdict != "accepted"
            print(json.dumps({"line": count, "verdict": verdict}))
        if count == 0:
            raise ValueError("expected at least one input/output record on stdin")
        return int(failed)
    elif args.command == "replay":
        result = replay(args.archive, _policies(args) if args.policies else None)
        if args.out:
            save(result, _new(args.out))
        _print_result(result, args.out)
    elif args.command == "compare":
        _json(compare(replay(args.archive)["rows"], args.base, args.candidate))
    else:
        return _benchmark(args)
    return 0


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return _dispatch(args)
    except (WorkerError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f"azad: {exc}", file=sys.stderr)
        return 2
