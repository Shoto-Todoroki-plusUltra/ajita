import { useEffect, useRef, useState } from "react";
import type { components } from "./api.generated";
import fixtures from "./experimentalFixtures.json" with { type: "json" };

type Capability = components["schemas"]["Capability"];
export type ExperimentalResult = components["schemas"]["ExperimentalResult"];
type Fixture = "B0" | "B1";
const capabilityUrl = "/api/experimental/timetable/local/capability";
const attemptUrl = "/api/experimental/timetable/local/attempt";
const states = [
  "disabled",
  "dependencies_unavailable",
  "restricted_test_mode",
  "genuine_execution_unavailable",
  "authorized_local_session",
  "restricted_guarded_test_mode",
];
const descriptions: Record<Capability["state"], string> = {
  disabled:
    "Experimental execution is disabled. Classical solving remains available.",
  dependencies_unavailable:
    "Optional dependencies are unavailable. Classical solving remains available.",
  restricted_test_mode:
    "Restricted synthetic test mode. No quantum simulation is executed.",
  authorized_local_session:
    "Authorized single-attempt local CPU simulation session. No quantum hardware.",
  restricted_guarded_test_mode:
    "Guarded nonquantum integration test session. No quantum sampling.",
  genuine_execution_unavailable:
    "Genuine execution is unavailable pending separate authorization.",
};
const unavailable = (value: unknown) =>
  value === null || value === undefined ? "Unavailable" : String(value);

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function capabilityValid(value: unknown): value is Capability {
  return (
    record(value) &&
    states.includes(String(value.state)) &&
    ((value.state === "authorized_local_session" &&
      value.genuine_execution_available === true &&
      value.mode === "local_cpu_quantum" &&
      ["B0", "B1"].includes(String(value.reserved_fixture))) ||
      (value.state === "restricted_guarded_test_mode" &&
        value.genuine_execution_available === false &&
        value.mode === "guarded_nonquantum_test" &&
        ["B0", "B1"].includes(String(value.reserved_fixture))) ||
      (!["authorized_local_session", "restricted_guarded_test_mode"].includes(
        String(value.state),
      ) &&
        value.genuine_execution_available === false &&
        [
          "synthetic_test_only",
          "local_cpu_quantum",
          "guarded_nonquantum_test",
        ].includes(String(value.mode)))) &&
    Array.isArray(value.supported_fixtures) &&
    value.supported_fixtures.length === 2 &&
    value.supported_fixtures.includes("B0") &&
    value.supported_fixtures.includes("B1")
  );
}
function resultValid(
  value: unknown,
  fixture: Fixture,
): value is ExperimentalResult {
  if (
    !record(value) ||
    value.fixture !== fixture ||
    value.instance_hash !== fixtures[fixture].instanceHash ||
    !(
      (value.execution_mode === "synthetic_test" &&
        value.backend === "synthetic_nonquantum_adapter" &&
        value.genuine_execution === false) ||
      (value.execution_mode === "guarded_nonquantum_test" &&
        value.backend === "guarded_nonquantum_executor" &&
        value.genuine_execution === false) ||
      (value.execution_mode === "local_cpu_quantum" &&
        value.backend === "statevector_cpu" &&
        value.genuine_execution === true)
    )
  )
    return false;
  if (
    ![
      "completed",
      "error",
      "timeout",
      "cancelled",
      "evidence_incomplete",
      "validation_error",
      "memory_limit",
    ].includes(String(value.execution_status)) ||
    !["complete", "partial", "empty", "unknown"].includes(
      String(value.evidence_completeness),
    ) ||
    !["persisted", "failed", "not_attempted"].includes(
      String(value.result_persistence),
    ) ||
    !["sealed", "failed", "not_attempted"].includes(String(value.seal_status))
  )
    return false;
  if (
    value.requested_shots_per_evaluation !==
      (value.execution_mode === "synthetic_test" ? 4 : 64) ||
    value.maximum_requested_shots !==
      (value.execution_mode === "synthetic_test" ? 16 : 256)
  )
    return false;
  if (
    ![
      "exact_reference",
      "absolute_gap",
      "best_original_objective_across_trace",
    ].every(
      (key) =>
        value[key] === null ||
        (Number.isSafeInteger(value[key]) && Number(value[key]) >= 0),
    )
  )
    return false;
  if (
    value.assignment !== null &&
    !(typeof value.feasible_shots === "number" && value.feasible_shots > 0)
  )
    return false;
  const keys = [
    "received_shots",
    "delivered_shots",
    "decoded_shots",
    "feasible_shots",
    "invalid_shots",
    "unvalidated_shots",
  ];
  if (
    !keys.every(
      (key) =>
        value[key] === null ||
        (Number.isSafeInteger(value[key]) && Number(value[key]) >= 0),
    )
  )
    return false;
  if (keys.every((key) => value[key] !== null)) {
    const [received, delivered, decoded, feasible, invalid, unvalidated] =
      keys.map((key) => Number(value[key]));
    if (!(
      decoded <= delivered &&
      delivered <= received &&
      feasible + invalid === decoded &&
      unvalidated === received - decoded
    ))
      return false;
    if (
      value.evidence_completeness === "complete" &&
      !(received === delivered && delivered === decoded)
    )
      return false;
  }
  if (
    !record(value.optimizer) ||
    !record(value.cleanup) ||
    !Array.isArray(value.unresolved_evaluation_ids) ||
    !Array.isArray(value.unknown_receipt_evaluation_ids) ||
    value.final_parameter_result !== null ||
    !Number.isFinite(value.backend_elapsed_s) ||
    Number(value.backend_elapsed_s) < 0
  )
    return false;
  if (value.assignment !== null) {
    if (
      !record(value.assignment) ||
      !Array.isArray(value.assignment.assignments) ||
      value.best_original_objective_across_trace === null ||
      !Number.isFinite(value.best_original_objective_across_trace)
    )
      return false;
    const instance = fixtures[fixture].instance;
    if (value.assignment.assignments.length !== instance.courses.length)
      return false;
    const placements = value.assignment.assignments;
    if (
      !placements.every(
        (p) =>
          record(p) &&
          instance.courses.some((c) => c.id === p.course_id) &&
          instance.rooms.some((r) => r.id === p.room_id) &&
          instance.slots.some((s) => s.id === p.slot_id),
      )
    )
      return false;
    if (
      !instance.courses.every(
        (c) => placements.filter((p) => p.course_id === c.id).length === 1,
      )
    )
      return false;
  } else if (value.best_original_objective_across_trace !== null) return false;
  return (
    typeof value.attempt_id === "string" &&
    [
      "none",
      "execution_failed",
      "contradictory_evidence",
      "finalization_failed",
    ].includes(String(value.issue))
  );
}

export function ExperimentalResultView({
  result,
}: {
  result: ExperimentalResult;
}) {
  const instance = fixtures[result.fixture].instance;
  const received = result.received_shots;
  const portions = [
    {
      label: "Feasible",
      value: result.feasible_shots,
      className: "evidence-feasible",
    },
    {
      label: "Invalid",
      value: result.invalid_shots,
      className: "evidence-invalid",
    },
    {
      label: "Unvalidated",
      value: result.unvalidated_shots,
      className: "evidence-unvalidated",
    },
  ];
  const canChart =
    received !== null &&
    received > 0 &&
    portions.every((p) => p.value !== null) &&
    portions.reduce((sum, p) => sum + (p.value ?? 0), 0) === received;
  return (
    <section
      className="experimental-result"
      aria-label={
        result.execution_mode === "local_cpu_quantum"
          ? "Local CPU simulation result"
          : "Synthetic integration result"
      }
    >
      <p className="synthetic-label">
        {result.execution_mode === "local_cpu_quantum"
          ? "Local CPU quantum-algorithm simulation — no quantum hardware"
          : "SYNTHETIC TEST — NONQUANTUM DATA"}
      </p>
      <h3>{result.fixture} · Evidence and outcome</h3>
      <dl className="metrics result-dimensions">
        <div>
          <dt>Execution outcome</dt>
          <dd>{result.execution_status}</dd>
        </div>
        <div>
          <dt>Evidence completeness</dt>
          <dd>{result.evidence_completeness}</dd>
        </div>
        <div>
          <dt>Result persistence</dt>
          <dd>{result.result_persistence}</dd>
        </div>
        <div>
          <dt>Integrity seal</dt>
          <dd>{result.seal_status}</dd>
        </div>
        <div>
          <dt>Optimizer-reported success / status</dt>
          <dd>
            {unavailable(result.optimizer?.reported_success)} /{" "}
            {unavailable(result.optimizer?.reported_status)}
          </dd>
        </div>
        <div>
          <dt>Candidate feasibility</dt>
          <dd>
            {result.assignment
              ? "Original-domain validated assignment supplied"
              : "No trusted feasible assignment supplied"}
          </dd>
        </div>
      </dl>
      <p>
        Completion, sealing, feasibility and optimizer convergence are separate
        observations. A seal establishes persisted integrity, not execution
        success.
      </p>
      {result.issue !== "none" && (
        <p role="alert" className="error">
          Reported issue: {result.issue}
        </p>
      )}
      <div className="table-scroll">
        <table aria-label="Evidence accounting">
          <thead>
            <tr>
              <th>Evidence stage</th>
              <th>Count</th>
            </tr>
          </thead>
          <tbody>
            {[
              [
                "Requested per evaluation",
                result.requested_shots_per_evaluation,
              ],
              ["Maximum requested per attempt", result.maximum_requested_shots],
              ["Received", received],
              ["Delivered", result.delivered_shots],
              ["Trusted decoded", result.decoded_shots],
              ["Feasible", result.feasible_shots],
              ["Invalid", result.invalid_shots],
              ["Unvalidated", result.unvalidated_shots],
            ].map(([label, count]) => (
              <tr key={String(label)}>
                <th>{label}</th>
                <td>{unavailable(count)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canChart ? (
        <figure
          aria-label="Received evidence breakdown"
          className="evidence-chart"
        >
          <div className="evidence-bar" aria-hidden="true">
            {portions.map((p) => (
              <span
                key={p.label}
                className={p.className}
                style={{ width: `${(100 * p.value!) / received!}%` }}
              />
            ))}
          </div>
          <figcaption>
            {portions
              .map(
                (p) =>
                  `${p.label}: ${p.value} (${((100 * p.value!) / received!).toFixed(2)}% of received)`,
              )
              .join(" · ")}
          </figcaption>
        </figure>
      ) : (
        <p>
          Evidence proportions unavailable: a known, nonzero received
          denominator and complete partition are required.
        </p>
      )}
      <p>
        Unresolved evaluations:{" "}
        {result.unresolved_evaluation_ids.length
          ? result.unresolved_evaluation_ids.join(", ")
          : "None reported"}
        . Unknown receipt evaluations:{" "}
        {result.unknown_receipt_evaluation_ids.length
          ? result.unknown_receipt_evaluation_ids.join(", ")
          : "None reported"}
        .
      </p>
      <dl className="metrics">
        <div>
          <dt>Best original objective across the trace</dt>
          <dd>{unavailable(result.best_original_objective_across_trace)}</dd>
        </div>
        <div>
          <dt>Exact original reference</dt>
          <dd>{unavailable(result.exact_reference)}</dd>
        </div>
        <div>
          <dt>Absolute optimality gap</dt>
          <dd>{unavailable(result.absolute_gap)}</dd>
        </div>
        <div>
          <dt>Final-parameter result</dt>
          <dd>Unavailable — never inferred from trace-best</dd>
        </div>
      </dl>
      <p>
        A zero gap indicates objective agreement with the reference; it does not
        establish optimizer convergence or quantum advantage.
      </p>
      {result.assignment && (
        <div className="table-scroll">
          <table
            aria-label={
              result.execution_mode === "local_cpu_quantum"
                ? "Validated local simulation timetable"
                : "Validated synthetic timetable"
            }
          >
            <thead>
              <tr>
                <th>Slot</th>
                {instance.rooms.map((room) => (
                  <th key={room.id}>{room.id}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {instance.slots.map((slot) => (
                <tr key={slot.id}>
                  <th>{slot.label}</th>
                  {instance.rooms.map((room) => (
                    <td key={room.id}>
                      {result
                        .assignment!.assignments.filter(
                          (p) => p.slot_id === slot.id && p.room_id === room.id,
                        )
                        .map((p) => p.course_id)
                        .join(", ") || "—"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <details>
        <summary>Timing, resources and integrity details</summary>
        <p>Backend elapsed: {result.backend_elapsed_s.toFixed(4)} seconds.</p>
        <p>{result.timing_scope}.</p>
        <p>
          {result.execution_mode === "local_cpu_quantum"
            ? "Native runner observations; external guardian cleanup is recorded separately."
            : result.execution_mode === "guarded_nonquantum_test"
              ? "Guarded nonquantum execution metadata. Readouts are synthetic; process and cleanup observations are reported separately."
              : "Synthetic adapter metadata — not independently measured native process behavior."}
        </p>
        <dl>
          <dt>Worker exit</dt>
          <dd>{unavailable(result.cleanup?.worker_exitcode)}</dd>
          <dt>Worker alive after cleanup</dt>
          <dd>{unavailable(result.cleanup?.worker_alive_after_cleanup)}</dd>
          <dt>Sampled worker RSS (bytes)</dt>
          <dd>{unavailable(result.cleanup?.observed_peak_worker_rss_bytes)}</dd>
          <dt>Forced cleanup</dt>
          <dd>{unavailable(result.cleanup?.forced_cleanup)}</dd>
          <dt>Attempt</dt>
          <dd>{result.attempt_id}</dd>
          <dt>Result integrity hash</dt>
          <dd>{unavailable(result.result_sha256)}</dd>
        </dl>
        <p>
          Sampled RSS is not a hard memory ceiling. Deadlines and cleanup are
          conditional; cleanup after parent death remains unverified.
        </p>
      </details>
    </section>
  );
}

export function ExperimentalTimetable() {
  const [capability, setCapability] = useState<Capability | null>(null);
  const [capabilityError, setCapabilityError] = useState("");
  const [fixture, setFixture] = useState<Fixture>("B0");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<ExperimentalResult | null>(null);
  const current = useRef<{
    controller: AbortController | null;
    generation: number;
    busy: boolean;
  }>({ controller: null, generation: 0, busy: false });
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    void (async () => {
      try {
        const response = await fetch(capabilityUrl, {
          signal: controller.signal,
        });
        const data: unknown = await response.json();
        if (!response.ok || !capabilityValid(data))
          throw new Error(
            "Experimental capability is unavailable or incompatible.",
          );
        if (active) {
          setCapability(data);
          if (data.reserved_fixture) setFixture(data.reserved_fixture);
        }
      } catch {
        if (active)
          setCapabilityError(
            "Capability request failed. Experimental execution remains unavailable.",
          );
      }
    })();
    return () => {
      active = false;
      controller.abort();
      current.current.generation++;
      current.current.controller?.abort();
      current.current.busy = false;
    };
  }, []);
  function invalidate() {
    if (
      capability?.mode === "local_cpu_quantum" ||
      capability?.mode === "guarded_nonquantum_test"
    )
      setCapability({
        ...capability,
        state: "genuine_execution_unavailable",
        genuine_execution_available: false,
      });
    current.current.generation++;
    current.current.controller?.abort();
    current.current.controller = null;
    current.current.busy = false;
    setPending(false);
    setResult(null);
  }
  async function run() {
    if (
      current.current.busy ||
      ![
        "restricted_test_mode",
        "authorized_local_session",
        "restricted_guarded_test_mode",
      ].includes(capability?.state ?? "")
    )
      return;
    current.current.busy = true;
    setPending(true);
    setResult(null);
    setMessage("");
    const generation = ++current.current.generation;
    const selected = fixture;
    const expectedMode =
      capability?.mode === "synthetic_test_only"
        ? "synthetic_test"
        : capability?.mode;
    const controller = new AbortController();
    current.current.controller = controller;
    try {
      const response = await fetch(attemptUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fixture: selected }),
        signal: controller.signal,
      });
      const data: unknown = await response.json();
      if (generation !== current.current.generation) return;
      if (!response.ok)
        throw new Error(
          response.status === 503
            ? "Server unavailable or busy. No automatic resubmission; wait for cleanup before trying again."
            : "Attempt request failed. No automatic resubmission.",
        );
      if (!resultValid(data, selected) || data.execution_mode !== expectedMode)
        throw new Error(
          "Incompatible or mismatched result rejected. No timetable displayed.",
        );
      setResult(data);
    } catch (error) {
      if (generation === current.current.generation)
        setMessage(
          error instanceof Error && error.name === "AbortError"
            ? "Request cancelled; server cleanup may temporarily retain admission. Worker termination is not established."
            : error instanceof Error
              ? error.message
              : "Request failed.",
        );
    } finally {
      if (generation === current.current.generation) {
        setPending(false);
        current.current.busy = false;
        current.current.controller = null;
        if (
          expectedMode === "local_cpu_quantum" ||
          expectedMode === "guarded_nonquantum_test"
        )
          setCapability((prev) =>
            prev
              ? {
                  ...prev,
                  state: "genuine_execution_unavailable",
                  genuine_execution_available: false,
                }
              : null,
          );
      }
    }
  }
  return (
    <section
      className="experimental-workspace"
      aria-label="Experimental timetable integration"
    >
      <div className="experimental-heading">
        <div>
          <p className="eyebrow">LOCAL INTEGRATION INSPECTION</p>
          <h2>Experimental evidence workspace</h2>
        </div>
        <p>
          {capability?.state === "authorized_local_session" ||
          capability?.state === "restricted_guarded_test_mode"
            ? "This foreground session reserves compute for one timetable attempt."
            : "Classical timetable solving above remains the default."}
        </p>
      </div>
      <p role="status">
        {capabilityError ||
          (capability
            ? descriptions[capability.state]
            : "Loading experimental capability…")}
      </p>
      <p>
        {capability?.state === "authorized_local_session"
          ? "One explicitly authorized local CPU simulation attempt is available. No quantum hardware or cloud jobs are submitted."
          : "Genuine B1 execution is unavailable without a verified authorized session. No quantum hardware or cloud jobs are submitted."}
      </p>
      {[
        "restricted_test_mode",
        "authorized_local_session",
        "restricted_guarded_test_mode",
      ].includes(capability?.state ?? "") && (
        <div className="experimental-controls">
          <p className="synthetic-label">
            {capability?.state === "authorized_local_session"
              ? "Local CPU quantum-algorithm simulation — no quantum hardware"
              : "SYNTHETIC TEST — NONQUANTUM DATA"}
          </p>
          <label htmlFor="experimental-fixture">
            Frozen integration workload
          </label>
          <select
            id="experimental-fixture"
            value={fixture}
            onChange={(e) => {
              invalidate();
              setFixture(e.target.value as Fixture);
              setMessage(
                "Workload changed; previous results cleared. Server cleanup may temporarily retain admission.",
              );
            }}
          >
            <option
              value="B0"
              disabled={
                !!capability?.reserved_fixture &&
                capability.reserved_fixture !== "B0"
              }
            >
              B0 · 2 courses · 1 room · 2 slots
            </option>
            <option
              value="B1"
              disabled={
                !!capability?.reserved_fixture &&
                capability.reserved_fixture !== "B1"
              }
            >
              B1 · 2 courses · 2 rooms · 2 slots
            </option>
          </select>
          <p>
            Math and Physics share lecturer L1 and cohort G1.{" "}
            {fixtures[fixture].instance.rooms.length} room(s), each capacity 30;
            Monday 09:00 and 10:00.{" "}
            {capability?.state === "restricted_test_mode"
              ? "Synthetic adapter budget: 4 readouts per evaluation, at most 16 per attempt."
              : "Frozen budget: 64 readouts per evaluation, at most 256 per attempt; guarded test mode is nonquantum."}
          </p>
          <div className="buttons">
            <button
              className="primary"
              disabled={pending}
              onClick={() => void run()}
            >
              {capability?.state === "authorized_local_session"
                ? "Run local quantum simulation"
                : "Run synthetic integration test"}
            </button>
            {pending && (
              <button
                onClick={() => {
                  invalidate();
                  setMessage(
                    "Request cancelled; server cleanup may temporarily retain admission. Worker termination is not established.",
                  );
                }}
              >
                Cancel request
              </button>
            )}
          </div>
          {pending && (
            <p role="status">
              Waiting for the response. No evaluation progress is streamed.
            </p>
          )}
        </div>
      )}
      {message && (
        <p role="alert" className="notice">
          {message}
        </p>
      )}
      {result && <ExperimentalResultView result={result} />}
    </section>
  );
}
