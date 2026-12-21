"""Compare valid executions in one problem, workload version and hardware pool.

See docs/analysis.md for the estimands, match rules and policy format.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from statistics import median

METRICS = ("wall_ns", "peak_bytes", "energy_uj", "cycles", "instructions",
           "power_w", "cache_misses", "branches", "branch_misses", "dram_bytes", "flops")
_BOOTSTRAPS = 200


@dataclass(frozen=True)
class _Measurement:
    value: float
    mad: float


def _summarize(values):
    if None in values:
        return None
    center = median(values)
    return _Measurement(center, median(abs(x - center) for x in values))


def _nonnegative(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def _panel(rows):
    """Require a complete, balanced design. Never drop a difficult case silently."""
    if not rows:
        raise ValueError("at least one observation required")
    grouped = defaultdict(dict)
    buckets = {}
    solutions, modes = set(), set()
    for row in rows:
        name, mode = row.get("solution"), row.get("mode")
        case, bucket, repeat = row.get("case_id"), row.get("bucket"), row.get("repeat")
        if (not isinstance(name, str) or not name or mode not in ("cold", "warm")
                or not isinstance(bucket, str) or not bucket
                or type(case) not in (str, int) or case == ""
                or type(repeat) is not int or repeat < 0):
            raise ValueError("invalid solution, mode, case_id, bucket or repeat")
        if buckets.setdefault(case, bucket) != bucket:
            raise ValueError(f"inconsistent bucket for case {case!r}")
        if type(row.get("wall_ns")) is not int or row["wall_ns"] <= 0:
            raise ValueError("wall_ns must be a positive integer")
        for metric in METRICS:
            if row.get(metric) is not None and not _nonnegative(row[metric]):
                raise ValueError(f"invalid {metric} reading")
        samples = grouped[name, mode, case]
        if repeat in samples:
            raise ValueError(f"duplicate observation for {name}, {mode}, {case}, {repeat}")
        samples[repeat] = row
        solutions.add(name)
        modes.add(mode)

    names = sorted(solutions)
    cases = defaultdict(list)
    for case in sorted(buckets, key=lambda c: (type(c).__name__, c)):
        cases[buckets[case]].append(case)
    panel = {}
    for mode in sorted(modes):
        for case in buckets:
            reference = grouped[names[0], mode, case]
            for name in names:
                samples = grouped[name, mode, case]
                if (not samples or samples.keys() != reference.keys()
                        or max(samples) != len(samples) - 1):
                    raise ValueError(f"unmatched cases or repeats for {name}, {mode}, {case}")
                panel[name, mode, case] = {
                    metric: _summarize([row.get(metric) for row in samples.values()])
                    for metric in METRICS
                }
    return names, sorted(modes), dict(sorted(cases.items())), panel


def _weights(weights, available, field):
    if not isinstance(weights, dict) or not weights or not weights.keys() <= set(available):
        raise ValueError(f"{field} must select observed groups")
    if not all(_nonnegative(v) and v > 0 for v in weights.values()):
        raise ValueError(f"{field} must contain positive finite values")
    total = math.fsum(weights.values())
    return {key: weights[key] / total for key in sorted(weights)}


def _policy(config, modes, cases):
    allowed = {"name", "objective", "mode", "mode_weights", "bucket_weights", "limits"}
    if config.keys() - allowed:
        raise ValueError(f"unknown policy fields {config.keys() - allowed}")
    if ("mode" in config) == ("mode_weights" in config):
        raise ValueError("specify exactly one of mode or mode_weights")
    modes_in = config.get("mode_weights")
    if "mode" in config:
        if config["mode"] not in modes:
            raise ValueError("policy mode not observed")
        modes_in = {config["mode"]: 1}
    mode_weights = _weights(modes_in, modes, "mode_weights")
    buckets = config.get("bucket_weights", dict.fromkeys(cases, 1))
    bucket_weights = _weights(buckets, cases, "bucket_weights")
    objective = config.get("objective", "wall_ns")
    if objective not in METRICS:
        raise ValueError("unknown objective")
    limits = config.get("limits", {})
    if not isinstance(limits, dict) or not all(
        k in METRICS and _nonnegative(v) for k, v in limits.items()
    ):
        raise ValueError("limits must map known metrics to nonnegative finite bounds")
    return mode_weights, bucket_weights, objective, limits


def _eligibility(names, cells, panel, objective, limits):
    accepted, excluded = [], {}
    for name in names:
        reasons = []
        for metric in sorted({objective, *limits}):
            measures = [panel[name, m, c][metric] for m, c, _ in cells]
            if None in measures:
                reasons.append(f"missing {metric}")
            elif metric in limits and max(x.value for x in measures) > limits[metric]:
                reasons.append(f"exceeds {metric} limit")
        if reasons:
            excluded[name] = reasons
        else:
            accepted.append(name)
    return accepted, excluded


def _points(left, right, objective):
    """Compare lower-is-better median ± MAD bands. Ties earn half a point."""
    metrics = ("wall_ns", "peak_bytes") if objective == "wall_ns" else (objective,)
    for metric in metrics:
        a, b = left[metric], right[metric]
        if a is None or b is None:
            break
        if abs(a.value - b.value) > a.mad + b.mad:
            return float(a.value < b.value)
    return 0.5


def _solve(matrix, rhs):
    """Eliminate a positive definite system in place using its upper triangle."""
    n = len(rhs)
    for i, row in enumerate(matrix):
        for j in range(i + 1, n):
            factor = row[j] / row[i]
            target = matrix[j]
            for k in range(j, n):
                target[k] -= factor * row[k]
            rhs[j] -= factor * rhs[i]
    for i in reversed(range(n)):
        rhs[i] = (rhs[i] - sum(matrix[i][j] * rhs[j] for j in range(i + 1, n))) / matrix[i][i]
    return rhs


def _fit(points, effective_cases):
    """Fit Bradley–Terry with one symmetric pseudo-draw per distinct pair."""
    n = len(points)
    if n < 2:
        return [1500.0] * n
    target = [(p * effective_cases + 0.5 * (n - 1)) / (effective_cases + 1)
              for p in points]
    # Newton iterations. Fix the last log ability to zero while solving,
    # then shift the whole pool to a mean of 1500 for display.
    logits = [0.0] * n
    for _ in range(60):
        strength = [math.exp(x) for x in logits]
        gradient = target.copy()
        info = [[0.0] * n for _ in range(n)]
        for i, j in combinations(range(n), 2):
            p = strength[i] / (strength[i] + strength[j])
            gradient[i] -= p
            gradient[j] -= 1 - p
            curvature = p * (1 - p)
            info[i][i] += curvature
            info[j][j] += curvature
            info[i][j] = -curvature
        if max(map(abs, gradient)) < 1e-9:
            break
        step = _solve(info[:-1], gradient[:-1])
        for i, delta in enumerate(step):
            logits[i] += delta
    else:
        raise ArithmeticError("Bradley–Terry fit did not converge")
    center = math.fsum(logits) / n
    return [1500 + (x - center) * 400 / math.log(10) for x in logits]


def _samples(cases, bucket_weights, seed):
    """Resample entire case identities together across solutions and modes."""
    rng = random.Random(seed)
    for trial in range(_BOOTSTRAPS + 1):
        sample = []
        for bucket, weight in bucket_weights.items():
            ids = cases[bucket]
            chosen = rng.choices(ids, k=len(ids)) if trial else ids
            sample.extend((case, weight / len(ids)) for case in chosen)
        yield sample


def _interval(draws):
    ordered = sorted(draws)
    return [ordered[math.ceil(p * len(ordered)) - 1] for p in (0.025, 0.975)]


def _ratings(names, panel, modes, cases, buckets, objective, seed, *, intervals=True):
    n = len(names)
    totals = {}
    draws = _samples(cases, buckets, seed)
    original = next(draws)
    effective_cases = 1 / math.fsum(w * w for _, w in original)
    for case, _ in original:
        scores = [0.0] * n
        for mode, weight in modes.items():
            records = [panel[name, mode, case] for name in names]
            for i, j in combinations(range(n), 2):
                point = _points(records[i], records[j], objective)
                scores[i] += weight * point
                scores[j] += weight * (1 - point)
        totals[case] = scores

    def aggregate(sample):
        return tuple(math.fsum(totals[c][i] * w for c, w in sample) for i in range(n))

    @lru_cache(maxsize=_BOOTSTRAPS + 1)
    def fit(points):
        return _fit(points, effective_cases)

    points = aggregate(original)
    elo = fit(points)
    bootstrap = [fit(aggregate(sample)) for sample in draws] if intervals else []
    return [
        {"solution": name, "elo": elo[i],
         "elo_ci95": _interval([v[i] for v in bootstrap]) if intervals else None,
         "score": points[i] / (n - 1) if n > 1 else None}
        for i, name in enumerate(names)
    ]


def _pareto(board, second):
    """Suppress incomplete fronts to avoid rewarding missing measurements."""
    if any(row[second] is None for row in board):
        return None

    def dominates(a, b):
        keys = ("wall_ns", second)
        return all(a[k] <= b[k] for k in keys) and any(a[k] < b[k] for k in keys)

    return sorted(b["solution"] for b in board if not any(dominates(a, b) for a in board))


def _scenario(design, config, seed, *, intervals=True):
    names, modes, cases, panel = design
    mw, bw, objective, limits = _policy(config, modes, cases)
    cells = [(m, c, wm * wb / len(cases[b]))
             for m, wm in mw.items() for b, wb in bw.items() for c in cases[b]]
    accepted, excluded = _eligibility(names, cells, panel, objective, limits)
    board = _ratings(accepted, panel, mw, cases, bw, objective, seed,
                     intervals=intervals) if accepted else []
    for row in board:
        for metric in METRICS:
            values = [(panel[row["solution"], m, c][metric], w) for m, c, w in cells]
            complete = all(v is not None for v, w in values)
            row[metric] = math.fsum(v.value * w for v, w in values) if complete else None
            if metric == "peak_bytes":
                row["max_peak_bytes"] = max(v.value for v, w in values) if complete else None
    board.sort(key=lambda r: (-r["elo"], r["solution"]))
    return {
        "mode_weights": mw, "bucket_weights": bw, "objective": objective, "limits": limits,
        "cases": sum(len(cases[b]) for b in bw), "leaderboard": board, "excluded": excluded,
        "pareto": {"time_memory": _pareto(board, "peak_bytes"),
                   "time_energy": _pareto(board, "energy_uj")},
    }


def analyze(rows: list[dict], *, policies=None, seed=0) -> dict:
    """Rank a balanced pool in each observed mode, plus optional named scenarios."""
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    design = _panel(rows)
    scenarios = {}
    if policies is not None:
        if not isinstance(policies, list):
            raise ValueError("policies must be a list of named scenarios")
        for policy in policies:
            name = policy.get("name") if isinstance(policy, dict) else None
            if not isinstance(name, str) or not name.strip() or name in scenarios:
                raise ValueError("each policy must have a unique nonempty name")
            scenarios[name] = _scenario(design, policy, seed)
    return {
        "modes": {m: _scenario(design, {"mode": m}, seed) for m in design[1]},
        "policies": scenarios,
        "method": {
            "rating": "Bradley-Terry, 1500 pool mean, one pseudo-draw per pair",
            "ties": "overlapping median +/- MAD, then peak memory for time objectives",
            "summary": "weighted mean of per-case medians",
            "uncertainty": "paired, bucket-stratified case bootstrap, 95% percentile",
            "bootstrap_reps": _BOOTSTRAPS, "seed": seed,
        },
    }


def _resource_delta(panel, base, candidate, mode, metric, sample, draws):
    changes = {}
    before = []
    after = []
    for case, weight in sample:
        a = panel[base, mode, case][metric]
        b = panel[candidate, mode, case][metric]
        if a is None or b is None:
            return None
        before.append(weight * a.value)
        after.append(weight * b.value)
        changes[case] = b.value - a.value

    def delta(weights):
        return math.fsum(changes[c] * w for c, w in weights)

    return {"base": math.fsum(before), "candidate": math.fsum(after),
            "delta": delta(sample), "delta_ci95": _interval([delta(d) for d in draws])}


def _accounting(rows, base, candidate, mode):
    """Exact identity on the raw matched workload, separate from the median estimator."""
    totals = {}
    for name in (base, candidate):
        samples = [r for r in rows if r["solution"] == name and r["mode"] == mode]
        if any(not r.get("cycles") or not r.get("instructions") for r in samples):
            return None
        totals[name] = [math.fsum(r[field] for r in samples)
                        for field in ("instructions", "cycles", "wall_ns")]
    ia, ca, ta = totals[base]
    ib, cb, tb = totals[candidate]
    return {
        "fewer_instructions_factor": ia / ib,
        "ipc_factor": (ib / cb) / (ia / ca),
        "cycles_per_elapsed_ns_factor": (cb / tb) / (ca / ta),
        "total_time_speedup": ta / tb,
    }


def compare(rows: list[dict], base: str, candidate: str) -> dict:
    """Ratio of expected times on identical workloads. Values above one favor candidate."""
    if base == candidate:
        raise ValueError("base and candidate must differ")
    names, modes, cases, panel = _panel(
        [row for row in rows if row.get("solution") in (base, candidate)]
    )
    if set(names) != {base, candidate}:
        raise ValueError("both base and candidate must be observed")
    results = {}
    for mode in modes:
        times = {name: {c: panel[name, mode, c]["wall_ns"].value
                        for ids in cases.values() for c in ids} for name in names}

        def summarize(sample):
            left, right = (math.fsum(times[name][c] * w for c, w in sample)
                           for name in (base, candidate))
            return {"base_wall_ns": left, "candidate_wall_ns": right,
                    "speedup": left / right, "cases": len(sample)}

        sample, *draws = _samples(cases, dict.fromkeys(cases, 1 / len(cases)), seed=0)
        results[mode] = {
            **summarize(sample),
            "cpu_accounting": _accounting(rows, base, candidate, mode),
            "speedup_ci95": _interval([summarize(sample)["speedup"] for sample in draws]),
            "buckets": {b: summarize([(c, 1 / len(ids)) for c in ids]) for b, ids in cases.items()},
            "resource_deltas": {
                key: _resource_delta(panel, base, candidate, mode, key, sample, draws)
                for key in METRICS if key != "wall_ns"
            },
        }
    return {"base": base, "candidate": candidate, "modes": results}
