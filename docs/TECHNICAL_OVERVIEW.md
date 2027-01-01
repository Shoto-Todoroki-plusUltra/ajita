# Technical overview

Typed original TSP/timetable models feed classical services and optional canonical
QUBO encoders. Upper-triangular coefficients count off-diagonal terms once. The binary
substitution x=(1-Z)/2 produces a diagonal Ising operator with an explicit identity
offset and optional positive normalization. Finite tests compare independently
expressed domain,polynomial,basis and mapping boundaries. These tests are not a proof
of arbitrary compiler correctness or optimizer quality.

The FastAPI application shares bounded admission across compute routes. Ordinary
startup preserves classical operation with no quantum imports. Experimental timetable
routes use strict fixture-only requests, typed capabilities and allowlisted results;
the React workspace keeps classical and experimental states separate. Exact schemas
are in schemas/openapi.json and generated frontend bindings.

Restricted genuine operation uses the fixed loopback foreground application under
an independent guardian. One-use local permission is source/environment/fixture/
options/session-bound. Worker identity and SDK-free readiness must be acknowledged
before numerical imports. The native engine owns one journal; worker/parent actor
streams persist intent,return,raw receipt,delivery,validation and completion separately.
The protocol does not infer cross-process chronology merely from file ordering.

Reconciliation accepts trusted decoding only after matching valid ordered actor
stages. Trusted decoded<=delivered<=received and feasible+invalid=decoded.
Complete consistent evidence requires equality across the pipeline. Durable worker-only
receipts remain unvalidated, not automatically invalid. Earlier valid evidence survives
later unresolved evaluations. Reported contradictions are diagnostic, not trusted candidates.

Result projection re-decodes accepted readouts against the original timetable.
A pre-seal immutable result.json is written, then seal.json hashes those exact bytes.
Only the returned result_persistence,seal_status and result_sha256 fields change after
successful writes. A seal can describe an honestly failed/partial attempt and is not
execution authentication. Failed finalization cannot claim sealed success.

The classical backend/frontend CI has passed on GitHub Actions Ubuntu24.04.
Native macOS arm64 remains the primary local environment. Optional quantum execution
and browser verification are separate scopes; no universal OS support,QPU execution
or advantage is established. OR-Tools latency remains a known limitation.
