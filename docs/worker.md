# Isolate generated code

Run the CLI on a dedicated Linux machine. Run inference elsewhere.

## Choose the worker

- **Local demo** runs trusted fixtures with host filesystem and network access. Never add external or generated code. Azad checks fixture paths and archives, then runs each in a fresh directory with a minimal environment, pinned CPU and 1 GiB address space per process.
- **gVisor** (`runsc`, default for models) builds and runs untrusted code in separate disposable offline containers. Missing images or runtimes stop execution. There is no host fallback.
- **Native Docker** (`--runtime runc`) shares the host kernel. Use only after risk review on a disposable, single-tenant machine. Docker and the controller must share PID and cgroup namespaces. Counters may still be unavailable. Never grant submissions perf capabilities.

## Before running a model

- Review the image. Pin its digest. Preinstall all dependencies.
- Restrict worker egress. Isolate Docker from other tenants. Audit privileged access.
- Scope controller credentials to the generation endpoint. Keep credentials, Docker sockets and expected answers outside both containers.
- Set host time and disk quotas. Check for orphaned containers after failures.

## Offline integration test

Use Linux, Docker, cgroup v2 and patched gVisor. Review the image digest before pulling. Azad never pulls images.

```sh
export IMAGE='python@sha256:1881c05f01b230414fa4b1fc23f0ac4890a34d1ebdfddbf8e06324dc0bf02ff3'
docker pull "$IMAGE"
AZAD_TEST_IMAGE="$IMAGE" python3 -B -m unittest tests.test_lab -v
```

- A stub supplies reviewed programs for all three tracks. The test checks public and hidden answers, non-root execution, separate scratch areas and absence of the Docker socket, test secret and `eth0`.
- Verify network policy, CPU pinning, cgroup limits and cleanup independently on each worker version. Discard test timings.

## Enforced limits

| Phase | Memory | Deadline | Output limit |
|---|---|---|---|
| Build | 4 GiB | 120 s including transport | 64 MiB tar stream |
| Run | 1 GiB | 5 s per request | 2 MiB per answer |

- Both phases use `/bin/sh`, a non-root UID, CPU affinity, bounded tmpfs, a read-only image and a 64-process cap.
- Both disable host mounts, networking, extra capabilities and privilege escalation.
- Only the runtime extracts build artifacts. Builds receive no scored inputs. Models receive no program logs.

## Control the timing

- Start cold timing when the waiting shell launches the program. Exclude compilation, container creation and staging.
- Start warm timing after a fixed number of untimed requests. JIT compilation may continue.
- Include transport and buffering until the answer newline. Validate afterwards. Run the controller on another core.
- Keep held-out inputs private. Inspect surprising results for precomputation or shifted startup costs. Repeat with independent seeds.
- Use one worker per leaderboard. Fix affinity and frequency policy. Leave SMT siblings idle.
- Azad records CPU, kernel, runtime, image, affinity and capabilities. Record idle controls, temperature and frequency policy separately. Check [counter scope](metrics.md).
