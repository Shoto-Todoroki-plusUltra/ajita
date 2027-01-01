# Ajita

**Verification-first classical and quantum optimization.**

Ajita is local scientific software for small symmetric traveling-salesperson problems
and classroom timetabling. Classical solvers remain first-class. Optional QUBO/Ising
representations and bounded CPU quantum-algorithm simulation expose mathematical
and execution boundaries for inspection. No quantum advantage, scalability or new
optimization method is established.

## Implemented workflows

- Depot-fixed symmetric TSP: exact small-instance reference and OR-Tools routing,
  optional position-based QUBO, Ising inspection and an optional local simulation interface.
- Single-event classroom timetabling: capacity,room,lecturer and cohort constraints,
  preference costs, bounded enumeration and OR-Tools CP-SAT; optional binary mapping.
- Finite coefficient/operator verification and original-domain feasibility/objective
  checking. An infeasible readout never receives an invented original objective.
- Experimental timetable application: strict B0/B1 fixtures, capability-driven UI,
  one-use local authorization, independently supervised foreground session,
  pre-SDK worker acknowledgment, actor journals and partial-evidence accounting.
  Genuine execution is unavailable by default.

The Python namespace remains `quantum_workload_studio` for compatibility.
This is a release candidate, not a production service.

## Installation and quickstart

The primary locally verified environment is native macOS arm64, Python 3.12.13 and
Node 24.22.0 / npm 11.19.1. Hosted classical CI was previously recorded on Ubuntu
24.04 for public baseline `5b5a6e49c2509018dca2fe072933cafe1d9f0644`.
Those hosted results do not verify this uncommitted candidate. Current candidate
checks are local; a future publication commit must pass its own hosted CI.
No other platform or optional simulator combination is established.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements/api-macos-arm64-py312.lock
# Build outside the reviewed source tree; in-place packaging leaves egg-info.
AJITA_BUILD_DIR=$(mktemp -d)
cp pyproject.toml LICENSE ATTRIBUTION.md "$AJITA_BUILD_DIR/"
cp -R src "$AJITA_BUILD_DIR/src"
python -m pip wheel --no-deps --no-build-isolation --wheel-dir "$AJITA_BUILD_DIR/dist" "$AJITA_BUILD_DIR"
python -m pip install --no-deps "$AJITA_BUILD_DIR"/dist/*.whl
qws --help
python -m quantum_workload_studio.timetable_cli --help
python -m uvicorn quantum_workload_studio.api.app:app --host 127.0.0.1 --port 8000 --workers 1
```

Use a platform-compatible pinned environment; Mac wheel hashes are not Linux hashes.
A build requires the pinned setuptools version in pyproject.toml. Optional quantum
dependencies are separately pinned in requirements/api-quantum-macos-arm64-py312.lock.
Classical imports and ordinary startup do not require Qiskit. Do not install optional
packages merely to use the classical workflows.

```sh
cd frontend
npm ci
npm run dev
```

Use http://127.0.0.1:5173 with the loopback API. Start with the classical TSP example
or timetable preset. The experimental selector refers to frozen fixtures, not the
edited classical JSON instance. See [usage](docs/DEMO.md) and the
[restricted local execution contract](docs/LOCAL_EXECUTION_CONTRACT.md) before
considering experimental operation. No runnable authorization is distributed.

## Verification and evidence

[Technical overview](docs/TECHNICAL_OVERVIEW.md) describes architecture and interfaces;
[verification](docs/VERIFICATION.md) describes mathematical and protected tests.
A normal result, a complete journal, optimizer-reported convergence, original-domain
feasibility, successful result persistence and an integrity seal are separate facts.
Partial attempts may retain durable but undelivered or unvalidated receipts.
Unknown values remain unknown. The best valid objective across the trace is not a
final-parameter performance measurement; final-parameter resampling is absent.

The public source manifest binds reviewed source files. It is a consistency record,
not a signature or proof that source models match a user's intended problem.
The exact publication allowlist and exporter avoid copying arbitrary newly added files.
Do not use a general review archive as a public-release boundary.

## Limitations

Models and simulator workloads are deliberately small. CPU statevector simulation
uses classical hardware. No QPU,provider/cloud execution,quantum speedup,statistical
algorithm comparison or production-grade process isolation is established.
Foreground supervision, deadlines and sampled RSS have explicit operating assumptions;
native parent-death cleanup and arbitrary-failure durability are not guaranteed.
The historical OR-Tools startup/tail-latency issue remains unresolved.

## License and contribution

Apache-2.0; see [LICENSE](LICENSE), [attribution](ATTRIBUTION.md),
[contributing](CONTRIBUTING.md) and [security guidance](SECURITY.md).
Preserve upstream notices and cite the actual software revision and dependencies.
No research DOI is assigned by this candidate. Prerelease package version: `0.2.0rc1` (npm: `0.2.0-rc.1`).
The proposed tag is `v0.2.0rc1`; no tag or release is implied by this source tree.
