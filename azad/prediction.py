"""Descriptive forecasts for new workloads in one fixed solution pool."""

import math
import random
from itertools import combinations

from .analysis import _panel, _points, _scenario


def _split(cases, seed):
    rng = random.Random(seed)
    training, held_out = {}, {}
    for bucket, ids in cases.items():
        # Sampling unique case IDs keeps all modes, solutions and repeats paired.
        test_ids = set(rng.sample(ids, math.ceil(len(ids) / 5)))
        training[bucket] = [case for case in ids if case not in test_ids]
        held_out[bucket] = [case for case in ids if case in test_ids]
    return training, held_out


def _errors(names, panel, mode, train, test, seed):
    # Only training IDs are traversed by the fit. Each measurement in panel
    # was reduced within its own solution, case and mode.
    data = names, [mode], train, panel
    report = _scenario(data, {"mode": mode}, seed, intervals=False)
    fitted = {row["solution"]: row for row in report["leaderboard"]}
    losses = {"elo": [], "mean_latency": [], "chance": []}
    ties = 0
    pairs = math.comb(len(names), 2)
    for a, b in combinations(names, 2):
        delta = fitted[b]["elo"] - fitted[a]["elo"]
        ta, tb = fitted[a]["wall_ns"], fitted[b]["wall_ns"]
        predictions = {
            "elo": 1 / (1 + 10 ** (delta / 400)),
            "mean_latency": 0.5 if ta == tb else float(ta < tb),
            "chance": 0.5,
        }
        for ids in test.values():
            outcomes = [_points(panel[a, mode, c], panel[b, mode, c], "wall_ns") for c in ids]
            ties += outcomes.count(0.5)
            for method, p in predictions.items():
                losses[method].append(math.fsum((p - x) ** 2 for x in outcomes) / len(ids))
    return {
        "brier": {k: math.fsum(v) / len(v) for k, v in losses.items()},
        "pairs": pairs,
        "outcomes": pairs * sum(map(len, test.values())),
        "ties": ties,
    }


def validate_forecast(rows: list[dict], seed: int = 0) -> dict:
    """Score forecasts on a deterministic 20% holdout per bucket, rounded up.

    Brier errors use match points as targets, including 0.5 for ties. Each pair
    and each bucket get equal mass. See docs/prediction.md for interpretation.
    """
    if not rows:
        return {"status": "insufficient"}
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    names, modes, cases, panel = _panel(rows)
    if len(names) < 2 or min(map(len, cases.values())) < 2:
        return {"status": "insufficient"}
    train, test = _split(cases, seed)
    return {
        "status": "ok",
        "seed": seed,
        "train_cases": sum(map(len, train.values())),
        "test_cases": sum(map(len, test.values())),
        "test_case_ids": [case for ids in test.values() for case in ids],
        "modes": {m: _errors(names, panel, m, train, test, seed) for m in modes},
        "method": "20% per bucket rounded up, equal buckets and pairs, ties worth 0.5",
    }
