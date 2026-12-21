"""Linux execution paths. Only the distributed, reviewed fixtures may run locally.

Docker workers get a read-only image plus a tmpfs. A build tar stream is passed
directly to the runtime sandbox. The parent never unpacks a guest filesystem.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic, perf_counter_ns
import hashlib
import io
import json
import os
import re
import resource
import selectors
import shutil
import signal
import subprocess
import tarfile
import uuid

from .metrics import Monitor, derived


FIXTURES = Path(__file__).parent / "fixtures"
LIMIT = 2 * 1024 * 1024
ARTIFACT_LIMIT = 64 * 1024 * 1024
# A shell blocks before exec. Release it with a blank line, then send request 1.
GATE = r"printf 'ready\n'; IFS= read -r _ || exit 1; exec /bin/sh ./run.sh"
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1",
       "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}


class Failure(Exception):
    """Safe outcome code. Do not expose program output to generating models."""


class WorkerError(RuntimeError):
    """Invalid infrastructure. Do not rate a partial batch."""


def encode(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def package(path: Path, *, ablate=False) -> tuple[dict, bytes]:
    """Create a canonical archive from a flat directory of regular files."""
    buf = io.BytesIO()
    files = {}
    with tarfile.open(mode="w", fileobj=buf, format=tarfile.USTAR_FORMAT) as tar:
        for file in sorted(path.iterdir()):
            # Installing a wheel can compile bundled Python sources in place.
            if (file.name == "__pycache__" and file.is_dir() and not file.is_symlink()
                    and path.resolve().parent.parent == FIXTURES.resolve()):
                continue
            if (file.is_symlink() or not file.is_file() or
                    not re.fullmatch(r"[a-zA-Z0-9_.+-]{1,96}", file.name)
                    or file.stat().st_size > LIMIT or len(files) >= 128):
                raise Failure("invalid_package")
            if file.name == "metadata.json":
                continue
            data = file.read_bytes()
            if file.name == "build.sh" and ablate:
                if data.count(b" -O3 ") != 1:
                    raise ValueError("expected one O3 flag for the controlled variant")
                data = data.replace(b" -O3 ", b" -O0 ")
            info = tarfile.TarInfo(file.name)
            info.size, info.mode = len(data), 0o700
            tar.addfile(info, io.BytesIO(data))
            files[file.name] = data
            if buf.tell() > LIMIT * 4:
                raise Failure("invalid_package")
    if "run.sh" not in files:
        raise Failure("missing_run_script")
    archive = buf.getvalue()
    try:
        meta = json.loads((path / "metadata.json").read_text())
        fields = {k: str(meta.get(k, "")) for k in ("language", "stack", "description")}
        fields.update(digest=hashlib.sha256(archive).hexdigest(),
                      build_script=files.get("build.sh", b"").decode(),
                      run_script=files["run.sh"].decode())
        if ablate:
            fields.update(stack=fields["stack"].replace("O3", "O0"),
                          description="Compiler ablation. Only -O3 changes to -O0.")
    except (OSError, ValueError, AttributeError) as e:
        raise Failure("invalid_metadata") from e
    return fields, archive


@dataclass(frozen=True)
class Artifact:
    local: Path | None = None
    archive: bytes = b""


def _pin(cpu: int) -> None:
    os.sched_setaffinity(0, {cpu})
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))


def _destroy(proc: subprocess.Popen, container: str | None):
    try:
        # The CLI uses --rm. Force removal if the deadline expired before exit.
        if container and proc.poll() is None:
            result = subprocess.run(["docker", "rm", "-f", container], timeout=10,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if result.returncode and b"No such container" not in result.stderr:
                raise WorkerError(f"unable to confirm cleanup of {container}")
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait(timeout=10)


def _check_docker_exit(proc):
    try:
        if proc.wait(timeout=0.25) == 125:
            raise WorkerError("Docker was unable to start the worker")
    except subprocess.TimeoutExpired:
        pass


def _exchange(proc: subprocess.Popen, data: bytes, *, line: bool, limit: int,
              timeout: float, eof: bool = False) -> bytes:
    """Nonblocking duplex transfer. Bound both writing to and reading from a child."""
    deadline = monotonic() + timeout
    out = bytearray()
    pending = memoryview(data)
    with selectors.DefaultSelector() as sel:
        if pending:
            sel.register(proc.stdin, selectors.EVENT_WRITE)
        sel.register(proc.stdout, selectors.EVENT_READ)
        while True:
            left = deadline - monotonic()
            if left <= 0:
                raise Failure("timeout")
            for key, _ in sel.select(left):
                if key.fileobj is proc.stdin:
                    try:
                        sent = os.write(key.fd, pending[:65536])
                    except BrokenPipeError as exc:
                        raise Failure("runtime_error") from exc
                    pending = pending[sent:]
                    if not pending:
                        sel.unregister(proc.stdin)
                        if eof:
                            proc.stdin.close()
                else:
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        if line or pending:
                            raise Failure("incomplete_output")
                        return bytes(out)
                    out.extend(chunk)
                    if len(out) > limit:
                        raise Failure("output_limit")
                    if line and b"\n" in chunk:
                        if pending or chunk.count(b"\n") != 1 or not chunk.endswith(b"\n"):
                            raise Failure("extra_output")
                        return bytes(out)


def _spawn(args, **kwargs):
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True,
                         **kwargs)
    os.set_blocking(p.stdin.fileno(), False)
    os.set_blocking(p.stdout.fileno(), False)
    return p


def _rss(pid: int | None) -> int | None:
    if pid:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024
        except (ValueError, OSError):
            pass
    return None


class Session:
    """A gated fresh process, usable for one cold case or a stream of warm ones."""

    def __init__(self, proc, container, archive, options, deadline, runtime=None):
        self.proc, self.container, self.monitor = proc, container, None
        self.fresh = True
        self.timeout = deadline
        self.pid = None
        self.memory_file = None
        try:
            ready = _exchange(proc, archive, line=True, limit=64, timeout=30)
            if ready != b"ready\n":
                raise Failure("invalid_gate")
            if not container:
                self.pid = proc.pid
            elif runtime == "runc":
                # Only supported on a local, dedicated Linux Docker worker.
                pid = int(subprocess.check_output(
                    ["docker", "inspect", "--format", "{{.State.Pid}}", container],
                    timeout=10, stderr=subprocess.DEVNULL))
                cg = Path(f"/proc/{pid}/cgroup").read_text()
                group = next((x[3:] for x in cg.splitlines() if x.startswith("0::")), "/")
                if group != "/" and ".." not in Path(group).parts and container:
                    self.memory_file = Path("/sys/fs/cgroup") / group.lstrip("/") / "memory.peak"
                    self.pid = pid
            self.monitor = Monitor(self.pid or proc.pid, **(options if self.pid else {"enabled": False}))
        except Failure:
            try:
                if container:
                    _check_docker_exit(proc)
            finally:
                self.close()
            raise
        except BaseException:
            self.close()
            raise

    def request(self, data: dict) -> tuple[object, dict]:
        request = (b"\n" if self.fresh else b"") + encode(data) + b"\n"
        self.fresh = False
        self.monitor.start()
        start = perf_counter_ns()
        raw = _exchange(self.proc, request, line=True, limit=LIMIT, timeout=self.timeout)
        wall = perf_counter_ns() - start
        stats = self.monitor.stop()
        if self.memory_file:
            try:
                peak = int(self.memory_file.read_text())
            except (OSError, ValueError):
                peak = None
        else:
            peak = _rss(self.pid)
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise Failure("malformed_output") from exc
        return answer, {"wall_ns": wall, "peak_bytes": peak, **stats, **derived(stats, wall)}

    def finish(self):
        self.proc.stdin.close()
        if _exchange(self.proc, b"", line=False, limit=LIMIT, timeout=self.timeout):
            raise Failure("extra_output")
        try:
            code = self.proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise Failure("timeout") from exc
        if code != 0:
            raise Failure("runtime_error")

    def close(self):
        if self.monitor is not None:
            self.monitor.close()
        try:
            _destroy(self.proc, self.container)
        finally:
            self.proc.stdin.close()
            self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.finish()
        finally:
            self.close()


class FixtureWorker:
    """For bundled, trusted demo code only. This is explicitly NOT a sandbox."""
    runtime = "local-fixtures"
    image = None

    def __init__(self, cpu: int, options: dict, timeout: float = 5):
        self.cpu, self.options, self.timeout = cpu, options, timeout

    def build(self, source: Path, archive: bytes, target: Path) -> Artifact:
        if source.resolve().parent.parent != FIXTURES.resolve():
            raise WorkerError("local execution is restricted to bundled fixtures")
        if archive != package(source)[1] and (
            not (source / "build.sh").exists() or archive != package(source, ablate=True)[1]
        ):
            raise WorkerError("modified fixture archives cannot be run locally")
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        # This tar was just constructed from a reviewed fixture. The build script
        # may contain the controlled optimization switch recorded in its digest.
        if (target / "build.sh").exists():
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                (target / "build.sh").write_bytes(tar.extractfile("build.sh").read())
            try:
                subprocess.run(["/bin/sh", "build.sh"], check=True, timeout=120,
                               cwd=target, env=ENV, stdout=subprocess.DEVNULL)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as e:
                raise Failure("build_error") from e
        return Artifact(local=target)

    def open(self, artifact: Artifact):
        if artifact.local is None:
            raise WorkerError("local worker refuses opaque artifacts")
        proc = _spawn(["/bin/sh", "-c", GATE], cwd=artifact.local, env=ENV,
                      preexec_fn=lambda: _pin(self.cpu))
        return Session(proc, None, b"", self.options, self.timeout)


class ImageWorker:
    """Dedicated Linux lab worker. No model-controlled host paths or Docker flags."""
    def __init__(self, image: str, cpu: int, options: dict, runtime="runsc", timeout=5):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*@sha256:[0-9a-f]{64}", image):
            raise ValueError("worker image must be pinned by repository@sha256:digest")
        if runtime not in {"runc", "runsc"}:
            raise ValueError("unsupported runtime")
        self.image, self.runtime = image, runtime
        self.cpu, self.options, self.timeout = cpu, options, timeout

    def _launch(self, command, build=False):
        name = "azad-" + uuid.uuid4().hex
        limit = "4g" if build else "1g"
        args = ["docker", "run", "-i", "--rm", "--pull=never", "--name", name,
                "--runtime", self.runtime, "--init=false", "--network=none", "--ipc=none",
                "--read-only", "--user=65534:65534", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", "--pids-limit=64",
                "--memory", limit, "--memory-swap", limit, "--cpuset-cpus", str(self.cpu),
                "--ulimit", "core=0", "--ulimit", "nofile=128:128", "--log-driver=none",
                "--tmpfs", "/work:rw,exec,nosuid,nodev,size=256m,mode=1777",
                "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777",
                "--workdir=/work", "--env=HOME=/tmp", "--env=OMP_NUM_THREADS=1",
                "--env=OPENBLAS_NUM_THREADS=1", "--env=MKL_NUM_THREADS=1",
                "--entrypoint=/bin/sh", self.image, "-ec", command]
        return name, _spawn(args)

    def build(self, source: Path, archive: bytes, target: Path) -> Artifact:
        name, proc = self._launch(
            "mkdir job; cd job; tar -xf -; if test -f build.sh; then /bin/sh build.sh >&2; fi; "
            "test -f run.sh; exec tar -cf - .", build=True)
        try:
            try:
                result = _exchange(proc, archive, line=False, limit=ARTIFACT_LIMIT,
                                   timeout=120, eof=True)
                status = proc.wait(timeout=5)
            except (Failure, subprocess.TimeoutExpired) as e:
                _check_docker_exit(proc)
                raise Failure("build_error") from e
            if status == 125:
                raise WorkerError("Docker could not start the build container")
            if status or not result:
                raise Failure("build_error")
            return Artifact(archive=result)
        finally:
            proc.stdin.close()
            proc.stdout.close()
            _destroy(proc, name)

    def open(self, artifact: Artifact):
        if not artifact.archive:
            raise WorkerError("empty runtime artifact")
        n = len(artifact.archive)
        name, proc = self._launch(
            f"mkdir job; cd job; head -c {n} >/tmp/input.tar; tar -xf /tmp/input.tar; "
            "rm /tmp/input.tar; " + GATE)
        return Session(proc, name, artifact.archive, self.options, self.timeout, self.runtime)
