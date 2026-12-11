# Correctness and verification

The software verifies original-domain constraints independently of optimizer energy. A successful solver status or low QUBO energy alone is not a feasibility proof.

## Included mathematical records

- [Four-city assignments](../evidence/mathematics/four-city-512.json): all 512 binary states, six feasible routes and 506 invalid strings; exact original optimum 4.
- [Original tours](../evidence/mathematics/four-city-routes.json): the six depot-fixed permutations.
- [Operator parity](../evidence/mathematics/tsp-operator-512.json): basis expectations plus identity offset versus the direct expression.
- [Tiny timetable certificates](../evidence/mathematics/b1-mathematical-summary.json): independent original enumeration/native solver checks and bounded binary energies.

These are recorded mathematical correctness artifacts, not fresh measurements or statistical quantum benchmarks. Computational basis expectations do not constitute sampled QAOA trials. The software additionally contains mapping tests across two domains, non-palindromic bit conventions and nonidentity layouts. Those checks establish correctness only within their stated finite fixtures and conventions.

## Test organization

`tests/test_classical.py`, `test_qubo.py`, `test_cli.py` and `test_timetable.py` cover domain/classical/math behavior. `tests/api/` covers strict requests, worker/resource/cancellation behavior. `tests/quantum/` includes optional SDK and sampler tests; running that suite can execute local CPU simulation. Frontend component tests use explicit fixtures; Playwright flows use a loopback backend. Do not confuse unit fixture output with a real solve.

Native macOS arm64 and pinned Python 3.12 / Node 24.22 dependencies have historical local verification. Runtime verification records are maintained separately from mathematical specifications; no new quantum sampling is implied by a successful classical test run. Remote CI status is not asserted. A full fresh install and selected classical regression gate should precede publication approval.

## Limitations

Known intermittent OR-Tools cold-start/tail delays remain unresolved. RSS/deadline polling and cleanup are not hard operating-system guarantees. TSP is synthetic/planar symmetric routing, not fleet dispatch; B1 is one event per course, not recurring institutional scheduling. B1 quantum execution is unsupported. No practical quantum advantage or novel optimizer is claimed. Established upstream Qiskit/OR-Tools methods and licenses remain credited.
