"""Private guardian-bound adapter. Ordinary startup never constructs this session."""

import os
import threading
import time
from pathlib import Path

from quantum_workload_studio.execution.foreground_session import identity
from quantum_workload_studio.execution.session_channel import authoritative_binding, exchange


class GuardedSession:
    def __init__(self, config):
        self.config = config
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.used = False
        self.verification = config["verification"]
        self.fixture = config["fixture"]
        expected = authoritative_binding(
            config["root"],
            self.fixture,
            config["nonce"],
            config["attempt_id"],
            verification=self.verification,
        )
        if expected != config["binding"]:
            raise ValueError("server source/environment binding mismatch")

    def rpc(self, command, **data):
        return exchange(
            self.config,
            command,
            identity=identity(os.getpid(), "parent", self.config["nonce"]).document(),
            **data,
        )

    def available(self):
        if self.used or self.done.is_set():
            return False
        try:
            return self.rpc("capability").get("available") is True
        except (ValueError, OSError, TypeError, KeyError):
            return False

    def dispatch(self, instance, research, options, *, path, cancel):
        from quantum_workload_studio.execution.local_b1 import run_b1

        return run_b1(
            instance,
            research,
            options,
            cancel=cancel,
            journal_path=path / "journal",
            session_barrier=self.config,
        )

    def execute(self, fixture, cancel):
        from quantum_workload_studio.api.experimental import (
            ExperimentalResult,
            finalize,
            fixture_input,
            private_root,
            project,
        )
        from quantum_workload_studio.execution.b1_journal import persist_result
        from quantum_workload_studio.execution.local_b1 import smoke_options

        started = time.monotonic()
        instance, research = fixture_input(fixture)
        if fixture != self.fixture:
            raise ValueError("fixture not reserved for this session")
        with self.lock:
            if self.used:
                raise ValueError("session already attempted")
            reservation = self.rpc("admit", fixture=fixture)["reservation"]
            self.used = True
        path = Path(self.config["state"]) / "attempts" / self.config["attempt_id"]
        final_result = None
        try:
            root = private_root(path.parent)
            path.mkdir(mode=0o700, exist_ok=False)
            if path.is_symlink() or path.resolve().parent != root.resolve():
                raise ValueError("attempt containment failure")
            persist_result(
                path / "private-provenance.json",
                {
                    "binding": self.config["binding"],
                    "reservation": reservation,
                    "guardian": self.config["guardian"],
                },
            )
            self.rpc("dispatch_started")
            outcome = {"execution_status": "error"}
            try:
                outcome = self.dispatch(
                    instance, research, smoke_options(), path=path, cancel=cancel
                )
            except Exception:
                # The engine owns the single journal. Never synthesize or replace it.
                outcome = {"execution_status": "cancelled" if cancel.is_set() else "error"}
            if cancel.is_set():
                outcome = {**outcome, "execution_status": "cancelled"}
            cleanup_keys = [
                "worker_exitcode",
                "worker_alive_after_cleanup",
                "forced_cleanup",
                "observed_peak_worker_rss_bytes",
            ]
            outcome = {
                **outcome,
                "cleanup": {
                    **{k: outcome.get(k) for k in cleanup_keys},
                    "monitor_unavailable": outcome.get("monitor_error") is not None
                    if "monitor_error" in outcome
                    else None,
                },
            }
            result = project(
                fixture,
                self.config["attempt_id"],
                instance,
                research,
                path / "journal",
                outcome,
                time.monotonic() - started,
            )
            reference = outcome.get("reference") or {}
            exact = (
                reference.get("objective")
                if reference.get("proven_optimal") is True
                and type(reference.get("objective")) is int
                else None
            )
            mode = "guarded_nonquantum_test" if self.verification else "local_cpu_quantum"
            result = result.model_copy(
                update={
                    "execution_mode": mode,
                    "backend": "guarded_nonquantum_executor"
                    if self.verification
                    else "statevector_cpu",
                    "genuine_execution": not self.verification,
                    "requested_shots_per_evaluation": 64,
                    "maximum_requested_shots": 256,
                    "exact_reference": exact,
                    "absolute_gap": result.best_original_objective_across_trace - exact
                    if exact is not None and result.best_original_objective_across_trace is not None
                    else None,
                    "backend_elapsed_s": time.monotonic() - started,
                    "cleanup_scope": "native runner observations; external guardian cleanup recorded separately",
                    "timing_scope": "guardian admission, attempt storage, engine computation and projection; excludes final persistence and HTTP latency",
                }
            )
            result = ExperimentalResult.model_validate(result.model_dump())
            final_result = finalize(path, result)
            return final_result
        finally:
            # A final report can fail; journal and consumed marker remain unchanged.
            try:
                self.rpc(
                    "finalized",
                    result_persisted=final_result is not None
                    and final_result.result_persistence == "persisted",
                    seal=final_result is not None and final_result.seal_status == "sealed",
                    result_sha256=final_result.result_sha256 if final_result is not None else None,
                )
            finally:
                self.done.set()


class NonquantumSession(GuardedSession):
    """Explicit fixed nonquantum boundary; never reports observed genuine data."""

    def __init__(self, config):
        if config.get("verification") is not True:
            raise ValueError("nonquantum session purpose required")
        super().__init__(config)

    def dispatch(self, instance, research, options, *, path, cancel):
        # Actual supervisor and pre-SDK handshake; no call to b1_worker or sampler.
        from quantum_workload_studio.execution import local
        from quantum_workload_studio.execution.b1_journal import (
            Journal,
            assemble_report,
            evidence_report,
        )
        from quantum_workload_studio.execution.local_b1 import Trace
        from quantum_workload_studio.execution.verification_worker import worker

        journal = Journal.create(
            path / "journal",
            {
                "instance_sha256": instance.instance_hash(),
                "artifact_sha256": research.artifact_sha256,
                "options": options.model_dump(),
                "instance": instance.model_dump(),
                "research": research.model_dump(),
                "evidence_mode": "execution",
                "evidence_origin": "SYNTHETIC GUARDED NONQUANTUM TEST",
            },
        )
        trace = Trace(instance, research, options, journal)
        try:
            journal.append("requested")
            outcome = local.supervise(
                {
                    "journal_path": str(journal.path),
                    "instance": instance.model_dump(),
                    "research": research.model_dump(),
                    "options": options.model_dump(),
                    "session_barrier": self.config,
                },
                options,
                cancel=cancel,
                target=worker,
                on_event=trace.on_event,
            )
            journal.append(
                "attempt_completed"
                if outcome["execution_status"] == "completed"
                else "interrupted",
                execution_status=outcome["execution_status"],
            )
            # Reference is independently original-domain enumerated, not a candidate source.
            from quantum_workload_studio.classical.timetable import enumerate_solve

            reference = enumerate_solve(instance)
            outcome["reference"] = {
                "objective": reference.objective,
                "proven_optimal": reference.proven_optimal,
            }
            return assemble_report(outcome, evidence_report(journal.path))
        finally:
            journal.close()
