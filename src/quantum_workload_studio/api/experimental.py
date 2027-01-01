"""Private bounded timetable API; genuine dispatch requires a guardian-bound session."""

import hashlib
import importlib.util
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Callable, Literal

from fastapi import Request
from pydantic import Field, model_validator

from quantum_workload_studio.execution.b1_journal import (
    Journal,
    accounting_consistent,
    canonical,
    evidence_report,
    persist_result,
)
from quantum_workload_studio.execution.research_mapping import (
    B1ResearchInput,
    artifact_digest,
    decode_b1_readouts,
    prepare_b1,
)
from quantum_workload_studio.models.timetable import (
    TimetableAssignment,
    TimetableInstance,
    original_objective,
    validate_assignment,
)
from quantum_workload_studio.models.tsp import StrictModel
from quantum_workload_studio.qubo.timetable import compile_qubo

Count = Annotated[int, Field(ge=0)]
ROOT = Path(__file__).resolve().parents[3]
FROZEN = {
    "B0": (6, "6288adbab65a00fd091344e71d80a25a1a326aa7ec21813ba2e0bc6e068a63e2"),
    "B1": (10, "b1139141bdcf8f8c4564a450d1b7eaf34d4879cdd18fdc28fc4a1d5fa1b99eca"),
}
GENUINE_DENIALS = []


@dataclass(frozen=True)
class SyntheticExecutor:
    """Trusted constructor-only test injection. Never accepted from HTTP or environment."""

    callback: Callable

    def __post_init__(self):
        if not callable(self.callback) or getattr(self.callback, "__module__", "").startswith(
            "quantum_workload_studio"
        ):
            raise ValueError("only an explicitly synthetic external test callback is supported")


class Attempt(StrictModel):
    fixture: Literal["B0", "B1"]


class Capability(StrictModel):
    state: Literal[
        "disabled",
        "dependencies_unavailable",
        "restricted_test_mode",
        "genuine_execution_unavailable",
        "authorized_local_session",
        "restricted_guarded_test_mode",
    ]
    reserved_fixture: Literal["B0", "B1"] | None = None
    genuine_execution_available: bool = False
    supported_fixtures: list[Literal["B0", "B1"]] = ["B0", "B1"]
    unsupported_workload_state: Literal["unsupported_workload"] = "unsupported_workload"
    mode: Literal["synthetic_test_only", "local_cpu_quantum", "guarded_nonquantum_test"] = (
        "synthetic_test_only"
    )
    release_blocker: Literal[
        "parent_death_cleanup_unverified", "restricted_external_supervision_only"
    ] = "parent_death_cleanup_unverified"


class Cleanup(StrictModel):
    worker_exitcode: int | None = None
    worker_alive_after_cleanup: bool | None = None
    forced_cleanup: bool | None = None
    observed_peak_worker_rss_bytes: Count | None = None
    monitor_unavailable: bool | None = None


class Optimizer(StrictModel):
    reported_success: bool | None = None
    reported_status: int | None = None
    convergence_verified: Literal[False] = False


class ExperimentalResult(StrictModel):
    attempt_id: str
    fixture: Literal["B0", "B1"]
    instance_hash: str
    execution_mode: Literal["synthetic_test", "local_cpu_quantum", "guarded_nonquantum_test"] = (
        "synthetic_test"
    )
    backend: Literal[
        "synthetic_nonquantum_adapter", "statevector_cpu", "guarded_nonquantum_executor"
    ] = "synthetic_nonquantum_adapter"
    genuine_execution: bool = False
    execution_status: Literal[
        "completed",
        "error",
        "timeout",
        "cancelled",
        "evidence_incomplete",
        "validation_error",
        "memory_limit",
    ]
    evidence_completeness: Literal["complete", "partial", "empty", "unknown"]
    result_persistence: Literal["persisted", "failed", "not_attempted"] = "not_attempted"
    seal_status: Literal["sealed", "failed", "not_attempted"] = "not_attempted"
    result_sha256: str | None = None
    requested_shots_per_evaluation: Count
    maximum_requested_shots: Count
    received_shots: Count | None
    delivered_shots: Count | None
    decoded_shots: Count | None
    feasible_shots: Count | None
    invalid_shots: Count | None
    unvalidated_shots: Count | None
    unresolved_evaluation_ids: list[int]
    unknown_receipt_evaluation_ids: list[int]
    assignment: TimetableAssignment | None = None
    best_original_objective_across_trace: int | None = None
    exact_reference: int | None = None
    absolute_gap: int | None = None
    optimizer: Optimizer = Field(default_factory=Optimizer)
    final_parameter_result: None = None
    cleanup: Cleanup = Field(default_factory=Cleanup)
    backend_elapsed_s: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    cleanup_scope: str = "synthetic callback metadata; not native process observations"
    timing_scope: Literal[
        "attempt allocation, evidence setup and injected adapter execution; excludes fixture/storage-root preparation, projection, final persistence and HTTP latency",
        "guardian admission, attempt storage, engine computation and projection; excludes final persistence and HTTP latency",
    ] = "attempt allocation, evidence setup and injected adapter execution; excludes fixture/storage-root preparation, projection, final persistence and HTTP latency"
    issue: Literal["none", "execution_failed", "contradictory_evidence", "finalization_failed"] = (
        "none"
    )

    @model_validator(mode="after")
    def counts(self):
        modes = {
            "synthetic_test": ("synthetic_nonquantum_adapter", False),
            "guarded_nonquantum_test": ("guarded_nonquantum_executor", False),
            "local_cpu_quantum": ("statevector_cpu", True),
        }
        if modes[self.execution_mode] != (self.backend, self.genuine_execution):
            raise ValueError("execution provenance mismatch")
        values = [
            self.received_shots,
            self.delivered_shots,
            self.decoded_shots,
            self.feasible_shots,
            self.invalid_shots,
            self.unvalidated_shots,
        ]
        if all(v is not None for v in values):
            received, delivered, decoded, feasible, invalid, unvalidated = values
            if not (
                decoded <= delivered <= received
                and feasible + invalid == decoded
                and unvalidated == received - decoded
            ):
                raise ValueError("receipt conservation violation")
            if self.evidence_completeness == "complete" and received != delivered:
                raise ValueError("complete evidence requires matched counts")
            if self.evidence_completeness == "complete" and received != decoded:
                raise ValueError("complete evidence requires decoded receipts")
        if (self.assignment is None) != (self.best_original_objective_across_trace is None):
            raise ValueError("assignment and original objective must be paired")
        if self.seal_status == "sealed" and (
            self.result_persistence != "persisted" or self.result_sha256 is None
        ):
            raise ValueError("sealed result requires persisted integrity")
        return self


def private_root(value):
    """Resolve server configuration only; reject symlink components before use."""
    root = Path(value).absolute()
    for part in [*reversed(root.parents), root]:
        if part.is_symlink():
            raise ValueError("symlink storage root")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not root.is_dir() or root.stat().st_mode & 0o077:
        raise ValueError("private storage root permissions required")
    return root


def allocate(root):
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(root, flags)
    try:
        name = str(uuid.uuid4())
        os.mkdir(name, mode=0o700, dir_fd=fd)
        path = root / name
        if path.is_symlink() or path.resolve().parent != root.resolve():
            raise ValueError("attempt containment failure")
        return name, path
    finally:
        os.close(fd)


def fixture_input(name):
    penalty, expected = FROZEN[name]
    path = ROOT / f"examples/research_mapping/{name}.json"
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("fixture integrity mismatch")
    instance = TimetableInstance.model_validate_json(path.read_text())
    artifact = compile_qubo(instance, penalty=penalty, scale=1.0)
    request = B1ResearchInput(
        schema_version=1,
        artifact=artifact,
        artifact_sha256=artifact_digest(artifact),
        normalization="ising_l1",
    )
    prepare_b1(instance, request)
    return instance, request


def project(name, attempt, instance, research, journal_path, outcome, elapsed):
    try:
        evidence = evidence_report(journal_path)
        if evidence["evidence_mode"] != "execution" or not accounting_consistent(evidence):
            raise ValueError("unsupported evidence scope")
    except (OSError, ValueError, TypeError, KeyError):
        evidence = None
    raw = evidence or {}
    status = outcome.get("execution_status", "error")
    if status not in {
        "completed",
        "error",
        "timeout",
        "cancelled",
        "validation_error",
        "memory_limit",
    }:
        status = "error"
    trusted = {}
    contradiction = False
    if evidence:
        for i, validation in evidence["validations"].items():
            receipt = evidence["raw_results"][i]
            try:
                verified = decode_b1_readouts(
                    instance, research, receipt["raw_counts"], receipt["logical_to_classical"]
                )
                # Only exact original decoder output may supply a trusted public candidate.
                if canonical(validation) != canonical(verified):
                    raise ValueError("validation claim mismatch")
                trusted[i] = verified
            except (ValueError, TypeError, KeyError):
                contradiction = True
    received = raw.get("recorded_received_shots")
    delivered = raw.get("parent_delivered_shots")
    decoded = sum(v["raw_shots"] for v in trusted.values()) if evidence else None
    feasible = sum(v["feasible_shots"] for v in trusted.values()) if evidence else None
    invalid = decoded - feasible if evidence else None
    best = min(
        (
            row
            for v in trusted.values()
            for row in v["decoded_rows"]
            if row["validation"]["feasible"]
        ),
        key=lambda row: row["original_objective"],
        default=None,
    )
    assignment = TimetableAssignment.model_validate(best["assignment"]) if best else None
    if assignment is not None:
        if (
            not validate_assignment(instance, assignment).feasible
            or original_objective(instance, assignment) != best["original_objective"]
        ):
            raise ValueError("original candidate inconsistency")
    complete = raw.get("evidence_completeness", "unknown")
    if contradiction:
        complete = "partial"
    if status == "completed" and (complete != "complete" or raw.get("failures")):
        status = "evidence_incomplete"
    optimizer = raw.get("optimizer_reported") or {}

    def exact_bool(value):
        return value if type(value) is bool else None

    def exact_int(value):
        return value if type(value) is int else None

    cleanup_data = outcome.get("cleanup") or {}
    cleanup = Cleanup(
        worker_exitcode=exact_int(cleanup_data.get("worker_exitcode")),
        worker_alive_after_cleanup=exact_bool(cleanup_data.get("worker_alive_after_cleanup")),
        forced_cleanup=exact_bool(cleanup_data.get("forced_cleanup")),
        observed_peak_worker_rss_bytes=exact_int(
            cleanup_data.get("observed_peak_worker_rss_bytes")
        ),
        monitor_unavailable=exact_bool(cleanup_data.get("monitor_unavailable")),
    )
    # Journal execution-error diagnostics are not themselves contradictory claims.
    integrity_failures = [
        f for f in raw.get("failures", []) if f.get("kind") not in {"error", "interrupted"}
    ]
    return ExperimentalResult(
        attempt_id=attempt,
        fixture=name,
        instance_hash=instance.instance_hash(),
        execution_status=status,
        evidence_completeness=complete,
        requested_shots_per_evaluation=4,
        maximum_requested_shots=16,
        received_shots=received,
        delivered_shots=delivered,
        decoded_shots=decoded,
        feasible_shots=feasible,
        invalid_shots=invalid,
        unvalidated_shots=received - decoded if evidence else None,
        unresolved_evaluation_ids=raw.get("unresolved_evaluation_ids", []),
        unknown_receipt_evaluation_ids=raw.get("unknown_receipt_evaluation_ids", []),
        assignment=assignment,
        best_original_objective_across_trace=best["original_objective"] if best else None,
        exact_reference=1,
        absolute_gap=best["original_objective"] - 1 if best else None,
        optimizer=Optimizer(
            reported_success=exact_bool(optimizer.get("success")),
            reported_status=exact_int(optimizer.get("status")),
        ),
        cleanup=cleanup,
        backend_elapsed_s=elapsed,
        issue="contradictory_evidence"
        if contradiction or integrity_failures
        else "execution_failed"
        if status != "completed" or raw.get("failures")
        else "none",
    )


def finalize(path, result):
    """Persist immutable pre-seal projection; seal attests those exact bytes only."""
    try:
        persist_result(path / "result.json", result.model_dump())
    except (OSError, TypeError, ValueError):
        return result.model_copy(
            update={
                "result_persistence": "failed",
                "seal_status": "failed",
                "issue": "finalization_failed",
            }
        )
    digest = None
    try:
        digest = hashlib.sha256((path / "result.json").read_bytes()).hexdigest()
        persist_result(
            path / "seal.json",
            {"schema_version": 1, "attempt_id": result.attempt_id, "result_sha256": digest},
        )
    except (OSError, TypeError, ValueError):
        return result.model_copy(
            update={
                "result_persistence": "persisted",
                "seal_status": "failed",
                "result_sha256": digest,
                "issue": "finalization_failed",
            }
        )
    return result.model_copy(
        update={"result_persistence": "persisted", "seal_status": "sealed", "result_sha256": digest}
    )


def register(
    app, bounded, error, *, enabled, executor, storage_root, dependency_probe=None, session=None
):
    if executor is not None and type(executor) is not SyntheticExecutor:
        raise ValueError("genuine runner injection forbidden")
    if session is not None:
        from quantum_workload_studio.api.guarded_session import GuardedSession, NonquantumSession

        if type(session) not in {GuardedSession, NonquantumSession} or executor is not None:
            raise ValueError("invalid genuine guardian session")
    probe = dependency_probe or (lambda: importlib.util.find_spec("qiskit") is not None)

    def capability():
        if enabled and session is not None:
            available = session.available()
            return Capability(
                state=(
                    "restricted_guarded_test_mode"
                    if session.verification
                    else "authorized_local_session"
                )
                if available
                else "genuine_execution_unavailable",
                mode="guarded_nonquantum_test" if session.verification else "local_cpu_quantum",
                genuine_execution_available=available and not session.verification,
                reserved_fixture=session.fixture,
                release_blocker="restricted_external_supervision_only",
            )
        if not enabled:
            state = "disabled"
        elif not probe():
            state = "dependencies_unavailable"
        elif executor is None:
            state = "genuine_execution_unavailable"
        else:
            state = "restricted_test_mode"
        return Capability(state=state)

    @app.get("/api/experimental/timetable/local/capability", response_model=Capability)
    async def capabilities():
        return capability()

    @app.post("/api/experimental/timetable/local/attempt", response_model=ExperimentalResult)
    async def attempt(data: Attempt, request: Request):
        state = capability().state
        if session is not None and state in {
            "authorized_local_session",
            "restricted_guarded_test_mode",
        }:
            if data.fixture != session.fixture:
                return error(
                    "unsupported_workload", "Fixture is not reserved for this session", 422
                )

            def controlled(cancel):
                try:
                    return session.execute(data.fixture, cancel)
                except (OSError, ValueError, TypeError, KeyError):
                    return error(
                        "session_unavailable",
                        "Guarded attempt unavailable; no automatic retry",
                        503,
                    )

            return await bounded(request, controlled)
        if state != "restricted_test_mode":
            return error(state, "Experimental B1 genuine execution is unavailable", 503)
        try:
            instance, research = fixture_input(data.fixture)
            if storage_root is None:
                raise ValueError("storage required")
            root = private_root(storage_root)
        except (ValueError, OSError):
            return error("configuration_error", "Experimental backend preparation unavailable", 503)

        def compute(cancel):
            started = time.monotonic()
            try:
                identifier, path = allocate(root)
                journal = Journal.create(
                    path / "journal",
                    {
                        "options": {"shots": 4, "max_evaluations": 4},
                        "instance_sha256": instance.instance_hash(),
                        "artifact_sha256": research.artifact_sha256,
                        "evidence_mode": "execution",
                        "evidence_origin": "SYNTHETIC API TEST ONLY",
                    },
                )
            except (ValueError, OSError):
                return error("storage_unavailable", "Attempt storage unavailable", 503)
            outcome = {"execution_status": "error"}
            try:
                journal.append("requested")
                try:
                    outcome = executor.callback(instance, research, journal, cancel)
                    if not isinstance(outcome, dict):
                        raise ValueError("invalid adapter outcome")
                except Exception:
                    journal.append("error", code="synthetic_adapter_failed")
                    outcome = {"execution_status": "error"}
                if cancel.is_set():
                    outcome = {**outcome, "execution_status": "cancelled"}
                try:
                    result = project(
                        data.fixture,
                        identifier,
                        instance,
                        research,
                        journal.path,
                        outcome,
                        time.monotonic() - started,
                    )
                except Exception:
                    # Keep durable receipts; an unavailable projection stays explicitly unknown.
                    result = ExperimentalResult(
                        attempt_id=identifier,
                        fixture=data.fixture,
                        instance_hash=instance.instance_hash(),
                        execution_status="validation_error",
                        evidence_completeness="unknown",
                        requested_shots_per_evaluation=4,
                        maximum_requested_shots=16,
                        received_shots=None,
                        delivered_shots=None,
                        decoded_shots=None,
                        feasible_shots=None,
                        invalid_shots=None,
                        unvalidated_shots=None,
                        unresolved_evaluation_ids=[],
                        unknown_receipt_evaluation_ids=[],
                        backend_elapsed_s=time.monotonic() - started,
                        issue="contradictory_evidence",
                    )
                return finalize(path, result)
            finally:
                journal.close()

        return await bounded(request, compute)
