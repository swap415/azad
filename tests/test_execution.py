"""Execution contracts, using only toy shell builtins or simulated Docker calls."""

from contextlib import contextmanager
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from azad import benchmark, execution as ex
from azad.problems import PROBLEMS


IMAGE = "local/worker@sha256:" + "a" * 64


class ProtocolTests(unittest.TestCase):
    def toy(self, body, timeout=2):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        Path(root.name, "run.sh").write_text(body)
        proc = ex._spawn(["/bin/sh", "-c", ex.GATE], cwd=root.name, env=ex.ENV)
        return ex.Session(proc, None, b"", {"enabled": False}, timeout)

    def test_clock_brackets_transport_and_first_launch_only(self):
        events = []
        clock = iter((100, 950, 2000, 2020))
        monitor = Mock()
        monitor.start.side_effect = lambda: events.append("start")
        monitor.stop.side_effect = lambda: events.append("stop") or {}
        monitor.close.side_effect = lambda: events.append("close")
        exchange = ex._exchange
        loads = json.loads

        def recorded(proc, data, **kwargs):
            events.append(data)
            return exchange(proc, data, **kwargs)

        def parse(raw, **kwargs):
            events.append("parse")
            return loads(raw, **kwargs)

        # The counter increments in the toy process, establishing warm process reuse.
        body = r'''n=0
while IFS= read -r line; do
    n=$((n+1))
    printf '[%s,%s]\n' "$n" "$line"
done'''
        with (
            patch.object(ex, "Monitor", return_value=monitor) as attach,
            patch.object(ex, "_exchange", side_effect=recorded),
            patch.object(ex, "perf_counter_ns", side_effect=lambda: events.append("tick") or next(clock)),
            patch.object(ex.json, "loads", side_effect=parse),
            self.toy(body) as session,
        ):
            attach.assert_called_once_with(session.proc.pid, enabled=False)
            first, cold = session.request({"x": 5})
            second, warm = session.request({"x": 6})
        self.assertEqual((first, second), ([1, {"x": 5}], [2, {"x": 6}]))
        self.assertEqual((cold["wall_ns"], warm["wall_ns"]), (850, 20))
        self.assertEqual(events, [
            b"",  # The ready gate completes outside either interval.
            "start", "tick", b'\n{"x":5}\n', "tick", "stop", "parse",
            "start", "tick", b'{"x":6}\n', "tick", "stop", "parse",
            b"", "close",
        ])

    def test_multichunk_exchange(self):
        data = {"message": "a" * 150000}
        with self.toy(r'''IFS= read -r line; printf '%s\n' "$line"''') as session:
            self.assertEqual(session.request(data)[0], data)

    def test_bad_responses_are_rejected_even_after_last_answer(self):
        for action, outcome in [
            (r"printf 'nope\n'", "malformed_output"),
            (r"printf '\377\n'", "malformed_output"),
            (r"printf '[1,2]'", "incomplete_output"),
            (r"printf '1\n2\n'", "extra_output"),
            (r"printf '1\n'; IFS= read -r end; printf 'late'", "extra_output"),
            (r"printf '1\n'; exit 3", "runtime_error"),
            (r"printf '12345678\n'", "output_limit"),
        ]:
            with self.subTest(action=action), patch.object(ex, "LIMIT", 8):
                with self.assertRaisesRegex(ex.Failure, f"^{outcome}$"):
                    with self.toy("IFS= read -r line; " + action) as session:
                        session.request({})
                self.assertIsNotNone(session.proc.poll())

    def test_timeout_during_request_reaps_child(self):
        with self.assertRaisesRegex(ex.Failure, "^timeout$"):
            # A second read blocks while the harness waits for the first answer.
            with self.toy("IFS= read -r first; IFS= read -r second", timeout=0.05) as session:
                session.request({})
        self.assertIsNotNone(session.proc.poll())
        self.assertTrue(session.proc.stdout.closed and session.proc.stdin.closed)


class PackagingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name)
        (self.source / "metadata.json").write_text('{"language":"Shell"}')

    def test_content_digest_and_flat_archive(self):
        with self.assertRaisesRegex(ex.Failure, "missing_run_script"):
            ex.package(self.source)
        (self.source / "run.sh").write_text("exit 0")
        meta, archive = ex.package(self.source)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            self.assertEqual(tar.getnames(), ["run.sh"])
            self.assertEqual(tar.extractfile("run.sh").read(), b"exit 0")
        (self.source / "metadata.json").write_text("{}")
        self.assertEqual(ex.package(self.source)[0]["digest"], meta["digest"])
        (self.source / "run.sh").write_text("exit 1")
        self.assertNotEqual(ex.package(self.source)[0]["digest"], meta["digest"])

    def test_reject_invalid_sources(self):
        path = self.source / "run.sh"
        path.symlink_to("metadata.json")
        with self.assertRaisesRegex(ex.Failure, "invalid_package"):
            ex.package(self.source)
        path.unlink()
        path.write_bytes(b"x" * (ex.LIMIT + 1))
        with self.assertRaisesRegex(ex.Failure, "invalid_package"):
            ex.package(self.source)
        path.write_bytes(b"\xff")
        with self.assertRaisesRegex(ex.Failure, "invalid_metadata"):
            ex.package(self.source)
        path.write_text("exit 0")
        (self.source / "nested").mkdir()
        with self.assertRaisesRegex(ex.Failure, "invalid_package"):
            ex.package(self.source)

    def test_local_worker_rejects_external_sources_and_generated_tracks(self):
        worker = ex.FixtureWorker(0, {})
        with self.assertRaises(ex.WorkerError):
            worker.build(self.source, b"", self.source / "target")
        with self.assertRaises(ex.WorkerError):
            worker.open(ex.Artifact(archive=b"unknown"))
        with self.assertRaises(ex.WorkerError):
            benchmark.evaluate(PROBLEMS["sort"], benchmark.Design(), worker,
                               [{"id": "trial", "track": "free"}], "test")

    def test_controlled_ablation_changes_only_the_optimization_flag(self):
        source = ex.FIXTURES / "sort" / "cpp-sort"
        original, standard = ex.package(source)
        control, variant = ex.package(source, ablate=True)
        self.assertNotEqual(original["digest"], control["digest"])
        self.assertEqual(original["build_script"].replace(" -O3 ", " -O0 "), control["build_script"])
        self.assertEqual(standard.replace(b" -O3 ", b" -O0 "), variant)
        with patch.object(ex.subprocess, "run") as compile_fixture:
            artifact = ex.FixtureWorker(0, {}).build(source, variant, self.source / "control")
            compile_fixture.assert_called_once()
            self.assertEqual((artifact.local / "build.sh").read_text(), control["build_script"])

    def test_installed_fixture_ignores_generated_bytecode_only(self):
        package_dir = self.source / "installed"
        folder = package_dir / "sort" / "python"
        folder.mkdir(parents=True)
        (folder / "metadata.json").write_text("{}")
        (folder / "run.sh").write_text("exit 0")
        before = ex.package(folder)
        (folder / "__pycache__").mkdir()
        with patch.object(ex, "FIXTURES", package_dir):
            self.assertEqual(ex.package(folder), before)
            artifact = ex.FixtureWorker(0, {}).build(folder, before[1], self.source / "work")
            self.assertFalse((artifact.local / "__pycache__").exists())
        with self.assertRaisesRegex(ex.Failure, "invalid_package"):
            ex.package(folder)

    def test_tampered_build_script_never_runs_on_local_worker(self):
        source = ex.FIXTURES / "sort" / "cpp-sort"
        _, archive = ex.package(source)
        altered = archive.replace(b" -O3 ", b" -O1 ")
        with patch.object(ex.subprocess, "run") as compile_fixture:
            with self.assertRaises(ex.WorkerError):
                ex.FixtureWorker(0, {}).build(source, altered, self.source / "build")
            compile_fixture.assert_not_called()


class ImageWorkerTests(unittest.TestCase):
    def test_failed_cleanup_still_reaps_cli(self):
        proc = Mock(pid=123)
        proc.poll.return_value = None
        failure = SimpleNamespace(returncode=1, stderr=b"daemon unavailable")
        with (patch.object(ex.subprocess, "run", return_value=failure) as remove,
              patch.object(ex.os, "killpg") as stop):
            with self.assertRaises(ex.WorkerError):
                ex._destroy(proc, "container")
            self.assertEqual(remove.call_args.args[0], ["docker", "rm", "-f", "container"])
            stop.assert_called_once_with(proc.pid, ex.signal.SIGKILL)
            proc.wait.assert_called_once()

    def test_docker_start_failure_is_not_a_submission_failure(self):
        worker = ex.ImageWorker(IMAGE, 4, {})
        proc = Mock()
        proc.wait.return_value = 125
        with (patch.object(worker, "_launch", return_value=("container", proc)),
              patch.object(ex, "_exchange", side_effect=ex.Failure("incomplete_output")),
              patch.object(ex, "_destroy") as destroy):
            with self.assertRaises(ex.WorkerError):
                worker.open(ex.Artifact(archive=b"input"))
            destroy.assert_called_once_with(proc, "container")
            destroy.reset_mock()
            with self.assertRaises(ex.WorkerError):
                worker.build(None, b"source", None)
            destroy.assert_called_once_with(proc, "container")

    def test_pinned_image_allowlisted_runtime_and_limits(self):
        for image in ["local:latest", "local@sha256:abc", "-flag/" + IMAGE]:
            with self.assertRaises(ValueError):
                ex.ImageWorker(image, 4, {})
        with self.assertRaises(ValueError):
            ex.ImageWorker(IMAGE, 4, {}, runtime="other")
        worker = ex.ImageWorker(IMAGE, 4, {})
        with self.assertRaises(ex.WorkerError):
            worker.open(ex.Artifact())
        for build, limit in [(True, "4g"), (False, "1g")]:
            with patch.object(ex, "_spawn") as spawn:
                worker._launch("command", build)
                args, = spawn.call_args.args
            for option in ["--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                           "--security-opt=no-new-privileges", "--pids-limit=64", "--user=65534:65534"]:
                self.assertIn(option, args)
            for option, value in [("--runtime", "runsc"), ("--memory", limit),
                                  ("--memory-swap", limit), ("--cpuset-cpus", "4")]:
                self.assertEqual(args[args.index(option) + 1], value)
            self.assertEqual(args[-3:], [IMAGE, "-ec", "command"])
            self.assertFalse({"--privileged", "--mount", "-v", "--volume"}.intersection(args))

    def test_build_transport_is_bounded_and_opaque(self):
        worker = ex.ImageWorker(IMAGE, 4, {})
        proc = Mock()
        proc.wait.return_value = 0
        with (patch.object(worker, "_launch", return_value=("container", proc)),
              patch.object(ex, "_exchange", return_value=b"opaque") as exchange,
              patch.object(ex, "_destroy") as destroy):
            result = worker.build(None, b"source", None)
            self.assertEqual(result, ex.Artifact(archive=b"opaque"))
            exchange.assert_called_once_with(proc, b"source", line=False, limit=ex.ARTIFACT_LIMIT,
                                             timeout=120, eof=True)
            destroy.assert_called_once_with(proc, "container")
            proc.wait.return_value = 125
            with self.assertRaises(ex.WorkerError):
                worker.build(None, b"source", None)
            proc.wait.return_value = 1
            with self.assertRaisesRegex(ex.Failure, "build_error"):
                worker.build(None, b"source", None)
            self.assertEqual(destroy.call_count, 3)

    def test_monitor_targets_container_pid_or_is_disabled(self):
        for runtime in ("runsc", "runc"):
            worker = ex.ImageWorker(IMAGE, 4, {"energy": True}, runtime)
            proc = Mock(pid=55)
            proc.wait.return_value = 0
            with (patch.object(worker, "_launch", return_value=("container", proc)),
                  patch.object(ex, "_exchange", side_effect=[b"ready\n", b"[]\n", b""]),
                  patch.object(ex.subprocess, "check_output", return_value=b"123") as inspect,
                  patch.object(Path, "read_text", side_effect=["0::/docker/group\n", "8192"]),
                  patch.object(ex, "_destroy"),
                  patch.object(ex, "Monitor") as monitor,
                  worker.open(ex.Artifact(archive=b"input")) as session):
                monitor.return_value.stop.return_value = {}
                _, stats = session.request({})
                if runtime == "runsc":
                    inspect.assert_not_called()
                    monitor.assert_called_once_with(proc.pid, enabled=False)
                    self.assertIsNone(stats["peak_bytes"])
                else:
                    inspect.assert_called_once()
                    monitor.assert_called_once_with(123, energy=True)
                    self.assertEqual(stats["peak_bytes"], 8192)


class BenchmarkTests(unittest.TestCase):
    @staticmethod
    def recording_worker(problem, sessions):
        @contextmanager
        def open_session(name):
            requests = []
            if name != "bad":
                sessions.append(requests)

            def request(data):
                requests.append(data)
                # Only a warm process ever sees a second request.
                answer = [] if name == "bad" and len(requests) == 2 else problem.reference(data)
                return answer, {"wall_ns": len(requests)}

            yield SimpleNamespace(request=request)

        return SimpleNamespace(open=open_session)

    def test_feedback_builds_and_checks_only_public_examples(self):
        problem = PROBLEMS["sort"]
        inputs = []

        @contextmanager
        def open_session(artifact):
            def request(data):
                inputs.append(data)
                return problem.reference(data), {"wall_ns": 32, "peak_bytes": None}

            yield SimpleNamespace(request=request)

        worker = SimpleNamespace(build=Mock(return_value=ex.Artifact()), open=open_session)
        info = benchmark.feedback(worker, problem, ex.FIXTURES / "sort" / "py-sort")
        self.assertEqual(inputs, [example["input"] for example in problem.examples])
        self.assertEqual(info["status"], "passed")
        self.assertEqual(info["passed"], len(inputs))
        self.assertNotIn("answers", info)

    def test_warmup_inputs_disjoint_even_for_repeated_extremes(self):
        # Distinct PRNG streams alone can still produce identical tiny arrays.
        for slug, seed in [("two-sum", 16), ("sort", 43)]:
            with self.subTest(problem=slug):
                problem = PROBLEMS[slug]
                design = benchmark.Design((2,), samples=3, repeats=1, seed=seed, warmups=3)
                cases = problem.generate(seed, [2], 3)
                sessions = []
                worker = self.recording_worker(problem, sessions)
                info = {"test": {"verified_observations": 0}}
                benchmark._measure(problem, design, cases, worker, {"test": "test"}, info, {})
                stream, = [batch for batch in sessions if len(batch) > 1]
                self.assertEqual(len(stream), design.warmups + len(cases))
                self.assertCountEqual(stream[design.warmups:], [case.data for case in cases])
                for warmup in stream[:design.warmups]:
                    self.assertNotIn(warmup, stream[design.warmups:])

    def test_balanced_modes_warmups_and_full_trace_exclusion(self):
        problem = PROBLEMS["sort"]
        design = benchmark.Design((8, 16), samples=2, repeats=2, seed=9, warmups=2)
        cases = problem.generate(9, [8, 16], 2)
        sessions = []
        worker = self.recording_worker(problem, sessions)
        artifacts = {"bad": "bad", "good": "good"}
        info = {name: {"status": "passed", "verified_observations": 0} for name in artifacts}
        evidence = {}
        rows = benchmark._measure(problem, design, cases, worker, artifacts, info, evidence)
        self.assertEqual({r["answer"] for r in rows}, set(evidence))
        self.assertCountEqual(evidence.values(), [problem.reference(c.data) for c in cases])
        self.assertEqual(info["bad"]["status"], "wrong_answer")
        self.assertEqual(info["bad"]["failure_mode"], "warm")
        self.assertEqual({row["solution"] for row in rows}, {"good"})
        self.assertEqual(len(sessions), (len(cases) + 1) * design.repeats)
        self.assertEqual(len(rows), 2 * len(cases) * design.repeats)
        for session in sessions:
            if len(session) > 1:
                self.assertEqual([len(c["nums"]) for c in session[:2]], [16, 16])
                self.assertCountEqual(session[2:], [case.data for case in cases])
        for repeat in range(design.repeats):
            for mode in ("cold", "warm"):
                batch = [r for r in rows if r["mode"] == mode and r["repeat"] == repeat]
                self.assertCountEqual([r["case_id"] for r in batch], [c.id for c in cases])
                expected = [1] * len(cases) if mode == "cold" else [3, 4, 5, 6]
                self.assertCountEqual([r["wall_ns"] for r in batch], expected)
