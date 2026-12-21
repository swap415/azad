"""Controlled generation of private research trials. Never executes submitted code."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import random
import re
import time
from typing import TYPE_CHECKING, Callable
import urllib.error
import urllib.parse
import urllib.request

if TYPE_CHECKING:
    from .problems import Problem


# Only source text is model-controlled in a matched trial.
_MATCHED = {
    "matched-python": ("main.py", "Python", "CPython 3", {
        "run.sh": "exec python3 -I -u main.py\n",
    }),
    "matched-cpp": ("main.cpp", "C++", "g++ · C++17 · O3", {
        "build.sh": "set -eu\ng++ -std=c++17 -O3 main.cpp -o solver\n",
        "run.sh": "exec ./solver\n",
    }),
}
_DEFAULTS = {
    "api_key_env": "AZAD_API_KEY", "tracks": ["free", *_MATCHED],
    "trials": 1, "attempts": 2, "seed": 0, "max_tokens": 4096, "timeout_s": 90,
    "toolchains": "",
}
_MAX_RESPONSE = 2 * 1024 * 1024


def validate_config(config: dict) -> dict:
    """Check the complete run design before requesting any completions."""
    if not isinstance(config, dict) or config.keys() - _DEFAULTS.keys() - {"models", "endpoint"}:
        raise ValueError("use only the keys in examples/experiment.json")
    cfg = {**_DEFAULTS, **config}
    for name in ("models", "tracks"):
        values = cfg.get(name)
        if (not isinstance(values, list) or not values
                or not all(isinstance(v, str) and v.strip() == v and 0 < len(v) <= 200
                           and v.isprintable() for v in values)
                or len(set(values)) != len(values)):
            raise ValueError(f"{name} must be a non-empty list of distinct names")
        cfg[name] = list(values)
    if set(cfg["tracks"]) - {"free", *_MATCHED}:
        raise ValueError("unknown track")
    if (not isinstance(cfg["toolchains"], str) or len(cfg["toolchains"]) > 2048
            or not cfg["toolchains"].isprintable()):
        raise ValueError("toolchains must be a short public description of the worker image")
    for name in ("trials", "attempts", "max_tokens", "timeout_s", "seed"):
        if type(cfg[name]) is not int or (name != "seed" and cfg[name] <= 0):
            raise ValueError(f"invalid integer for {name}")
    if not isinstance(cfg.get("endpoint"), str):
        raise ValueError("provide a full chat completions endpoint")
    url = urllib.parse.urlsplit(cfg["endpoint"])
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not url.hostname or url.username is not None or url.query or url.fragment
            or not url.path.strip("/") or url.port == 0 or "\\" in url.netloc
            or any(ord(ch) <= 32 for ch in cfg["endpoint"])
            or not (url.scheme == "https" or (local and url.scheme == "http"))):
        raise ValueError("use HTTPS without credentials or query strings, or loopback HTTP")
    env = cfg["api_key_env"]
    if not (local and env is None) and not (
        isinstance(env, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", env)
    ):
        raise ValueError("api_key_env must name an environment variable")
    return cfg


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _chat(endpoint: str, key: str | None, request: bytes, timeout: int) -> dict:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(endpoint, data=request, headers=headers, method="POST")
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise ValueError("oversized completion")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                      parse_constant=_finite, parse_float=_finite)


def _prompt(problem: Problem, track: str, cfg: dict) -> str:
    if track == "free":
        rule = (
            'Return a JSON object with keys "language", "stack", "description" '
            '(short strings) and "files" (map of flat filenames to complete text). '
            'Include run.sh and optionally build.sh, both invoked by /bin/sh from the '
            'package root. You may mix languages and choose flags. No network access. '
            'Do not include metadata.json. Names start with ASCII letters or digits '
            'and allow only letters, digits, dot, plus, minus and underscore. '
            'Use at most 32 files and 512 KiB total.'
        )
        if cfg["toolchains"]:
            rule += " Available in the worker image: " + cfg["toolchains"]
    else:
        filename, language, _, scripts = _MATCHED[track]
        rule = (
            f'Return a JSON object with only "description" (short string) and "files" '
            f'(an object with only "{filename}" containing the complete {language} source text). '
            f'Use the standard library. Do not invoke other tools or change build settings. '
            f'The harness provides these fixed scripts: {json.dumps(scripts)}'
        )
    return (
        "Solve this problem correctly, then optimize both startup and steady-state latency "
        "and resource use. Read one compact, sorted-key UTF-8 JSON object per line from "
        "stdin until EOF. Write one complete JSON answer per line and flush immediately. "
        "Support both a single request and multiple requests in one process. "
        f"Each attempt is a replacement. Only the last of {cfg['attempts']} attempts is scored. "
        "Reply with JSON only, without markdown. " + rule + "\n\n"
        + problem.statement + "\nPublic examples:\n" + json.dumps(problem.examples, sort_keys=True)
    )


def _unique(pairs: list) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def _package(content: str, track: str, directory: Path) -> None:
    value = json.loads(content, object_pairs_hook=_unique)
    keys = {"files", "description"}
    if track == "free":
        keys.update(("language", "stack"))
    if not isinstance(value, dict) or value.keys() != keys:
        raise ValueError("invalid package fields")
    files = value.pop("files")
    if not all(isinstance(v, str) and v.strip() and len(v) <= 1024
               and v.isprintable() for v in value.values()):
        raise ValueError("invalid package metadata")
    if not isinstance(files, dict) or not 1 <= len(files) <= 32:
        raise ValueError("invalid file count")
    for name, data in files.items():
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,95}", name)
                or name.casefold() == "metadata.json" or not isinstance(data, str)
                or "\0" in data):
            raise ValueError("invalid file")
    if sum(len(v.encode("utf-8")) for v in files.values()) > 512 * 1024:
        raise ValueError("oversized files")
    if track == "free":
        if not files.get("run.sh", "").strip():
            raise ValueError("missing run.sh")
    else:
        filename, language, stack, scripts = _MATCHED[track]
        if files.keys() != {filename} or not files[filename].strip():
            raise ValueError("matched trials allow only the required source")
        files.update(scripts)
        value.update(language=language, stack=stack)
    directory.mkdir(mode=0o700)
    for name, data in files.items():
        with (directory / name).open("x", encoding="utf-8") as stream:
            stream.write(data)
    _save(directory / "metadata.json", value)


def _save(path: Path, obj: object) -> None:
    with path.open("x", encoding="utf-8") as out:
        json.dump(obj, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def _public(info: dict) -> dict:
    # Never forward compiler logs, filenames, arbitrary exception strings or hidden inputs.
    result = {}
    status = info.get("status")
    if isinstance(status, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", status):
        result["status"] = status
    else:
        result["status"] = "unknown"
    for field in ("passed", "total", "wall_ns", "build_ms", "peak_bytes"):
        v = info.get(field)
        if type(v) in (float, int) and math.isfinite(v):
            result[field] = v
    return result


def generate(config: dict, problem: Problem, directory: Path,
             feedback: Callable[[Path], dict]) -> list[dict]:
    """Run an explicitly authorized experiment against an OpenAI-compatible endpoint.

    The caller supplies a trusted, sandboxed public-example evaluator and keeps the
    private corpus separate. No generated program is executed by this module.
    """
    cfg = validate_config(config)
    env = cfg["api_key_env"]
    key = os.getenv(env) if env else None
    if env and not key:
        raise ValueError(f"missing API key environment variable {env}")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or any(directory.iterdir()):
        raise ValueError("generation directory must be empty and private")
    order = [
        {"id": f"m{i:02d}-{track}-t{trial:03d}", "model": model, "track": track, "trial": trial}
        for i, model in enumerate(cfg["models"], 1)
        for track in cfg["tracks"] for trial in range(1, cfg["trials"] + 1)
    ]
    random.Random(cfg["seed"]).shuffle(order)
    _save(directory / "experiment.json", {
        "config": cfg, "problem": problem.slug, "problem_version": problem.version,
        "selection": "last", "order": order,
    })
    results = []
    for job in order:
        root = directory / job["id"]
        root.mkdir(mode=0o700)
        messages = [{"role": "user", "content": _prompt(problem, job["track"], cfg)}]
        for n in range(1, cfg["attempts"] + 1):
            attempt = root / f"attempt-{n:03d}"
            attempt.mkdir(mode=0o700)
            payload = {"model": job["model"], "messages": messages, "max_tokens": cfg["max_tokens"]}
            request = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
            (attempt / "request.json").write_bytes(request)
            record = {"request_sha256": hashlib.sha256(request).hexdigest(),
                      "attempt": n, "selected": n == cfg["attempts"]}
            start = time.monotonic()
            text = None
            try:
                response = _chat(cfg["endpoint"], key, request, cfg["timeout_s"])
                text = response["choices"][0]["message"]["content"]
                if not isinstance(text, str):
                    raise ValueError("empty completion")
                # JSON can decode a lone surrogate, which is not valid UTF-8.
                text.encode("utf-8")
            except urllib.error.HTTPError as e:
                record.update(status="http_error", http_status=e.code)
                e.close()
            except (OSError, http.client.HTTPException):
                record.update(status="transport_error")
            except (ValueError, TypeError, KeyError, IndexError, RecursionError):
                record.update(status="invalid_response")
            record["request_ms"] = round((time.monotonic() - start) * 1000, 3)
            path = None
            if "status" not in record:
                _save(attempt / "completion.json", response)
                messages.append({"role": "assistant", "content": text})
                try:
                    _package(text, job["track"], attempt / "package")
                except (ValueError, RecursionError):
                    record["status"] = "invalid_package"
                else:
                    path = attempt / "package"
                    record["status"] = "generated"
                    record["feedback"] = _public(feedback(path))
            _save(attempt / "attempt.json", record)
            if messages[-1]["role"] == "assistant" and n < cfg["attempts"]:
                outcome = record.get("feedback", {"status": record["status"]})
                messages.append({"role": "user", "content":
                    "Public check: " + json.dumps(outcome, sort_keys=True)
                    + ". Return an improved complete package. Attempts left: "
                    + str(cfg["attempts"] - n)})
        results.append({**job, "path": path, "status": record["status"]})
    _save(directory / "results.json", [
        {**r, "path": str(r["path"].relative_to(directory)) if r["path"] else None}
        for r in results
    ])
    return results
