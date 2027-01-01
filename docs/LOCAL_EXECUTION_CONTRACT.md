# Restricted local execution contract

The experimental timetable application is disabled by default. Installing quantum
packages or changing a server flag does not grant genuine execution permission.
Ordinary startup retains the classical timetable and TSP interfaces. A genuine
experimental session is an explicitly invoked, foreground, loopback-only, single
operator session. It is not a persistent or remotely accessible job service.

Only the frozen B0 and B1 classroom fixtures are admitted. The server controls
compilation and independently validates original-domain assignments. HTTP requests
contain only a fixture identifier; code, paths, callbacks and arbitrary QUBOs are
not accepted. A session reserves compute for one attempt and rejects competing
classical or TSP work. Cancellation retains admission until owned cleanup completes.

The independent guardian owns a fixed application entrypoint, parent and worker
identity registry, process-group/session checks and a pre-SDK acknowledgment channel.
The worker must receive its matching acknowledgment before numerical/SDK imports,
circuit construction, optimization or sampling. The approved runtime helper is tracked.
No arbitrary command launcher or provider fallback is supplied.

Local operator authorization is distinct from an enable flag. A fresh private
authorization binds the manifest source identity, exact fixture/hash, runtime
protocol, fixed options, Python/dependency/lock/build identity, session nonce, attempt
UUID, expiration and maximum attempts=1. It is atomically consumed before dispatch,
including failed or interrupted attempts. The frontend cannot create permission.
Never share armed sessions or authorization files. There is no automatic retry.
The historical purpose literal in the versioned runtime schema is retained for
compatibility; its name grants no permission by itself.

Frozen genuine settings are CPU StatevectorSampler V2, QAOA p=1,64 shots/evaluation,
at most4 evaluations/256 requested shots, initialization seed900001, sampler seed
900001+evaluation, transpiler7/level1, COBYLA maxiter4/rhobeg0.5/tol0.001, penalty6
for B0 and10 for B1, scale1 and Ising L1 normalization. The computation option is20s,
sampled worker RSS limit512MiB and one numerical thread is requested. No tuning,
warmup, final-parameter resampling, repair, oracle candidate or classical fallback.

Guardian allocations are readiness5s,admission8s,compute20s,native cleanup2s,
finalization5s and external safety5s:45s overall. Operator verification may impose a
separate55s outer observation deadline. These are scheduled software checks, not
hard OS guarantees. Sampled RSS is not an absolute memory ceiling.

The source checkout must contain a valid SOURCE_MANIFEST.json and reviewed frontend
build. The guardian binds actual assets and environment; a wheel-only core install
is not an armed experimental application. Genuine sessions require deliberate local
operator commissioning and safe private directories. Normal startup never creates
authorization. The fixed server accepts only its exact nonempty browser Origin
http://127.0.0.1:8765; ordinary development servers retain their separate5173 policy.
Origin filtering is not owner authentication and missing-Origin behavior is preserved.

Native versus external cleanup must be reported separately. Parent-death mitigation
by the external guardian does not establish native parent-death cleanup. Guardian
failure, PID-check/signal races, abrupt filesystem failure and arbitrary interruption
remain limitations. No production process isolation, universal durability, adversarial
execution authentication, hardware execution or quantum advantage is claimed.

Run any reviewed experimental session from the complete verified source checkout
with `PYTHONPATH=src` and the pinned interpreter, so root/fixture/build resolution
uses that checkout. Inspect `python -m quantum_workload_studio.execution.application_guardian
--help` for the fixed local operator interface before commissioning. A bare installed
wheel does not supply the source manifest, frozen examples or frontend assets. The
protocol JSON is included as package data, but does not arm a session. No live
authorization template or auto-commissioning command is distributed.

## Pristine source versus installation

Build wheels from a separate copy of pyproject.toml, LICENSE, ATTRIBUTION.md
and src/, as in the README.
An in-place install/build can add egg-info beneath src/; the inventory intentionally
rejects that unapproved residue. Do not loosen verification or delete evidence to
arm a session. Keep the reviewed source tree and its generated frontend assets
separate from packaging work directories. Installing a wheel or importing an SDK
does not grant execution authorization. Version metadata alone is not source identity.
