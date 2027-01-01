"""Bounded timetable simulation engine; use guardian-owned application admission."""

import hashlib
import io
import math
import os
import time
import uuid
from pathlib import Path

from quantum_workload_studio.execution import local
from quantum_workload_studio.execution.b1_journal import (
    Journal,
    assemble_report,
    evidence_report,
    receive_evaluation,
)
from quantum_workload_studio.execution.research_mapping import (
    B1ResearchInput,
    check_research_options,
    decode_b1_readouts,
    prepare_b1,
)
from quantum_workload_studio.models.timetable import TimetableInstance


def smoke_options():
    return local.LocalOptions(
        seed=900001,
        shots=64,
        reps=1,
        max_evaluations=4,
        timeout_s=20.0,
        memory_limit_mb=512,
        backend="statevector",
        transpiler_seed=7,
        optimization_level=1,
    )


def check_options(options):
    options = check_research_options(options)
    if (
        options.shots > 64
        or options.max_evaluations != 4
        or options.seed != 900001
        or options.transpiler_seed != 7
        or options.optimization_level != 1
    ):
        raise ValueError(
            "Bounded execution only: <=64 shots, 4 evaluations, seed 900001, compiler seed 7/level 1"
        )
    return options


def build_circuit(mapping, options, *, initial_layout=None, classical_map=None, coupling_map=None):
    """Compile and inspect wiring without any sampler. Extra layouts are test-only."""
    from qiskit import qpy, transpile
    from qiskit.circuit.library import qaoa_ansatz

    operator, offset = mapping.sparse_operator()
    n = operator.num_qubits
    classical_map = list(range(n)) if classical_map is None else classical_map
    if (
        type(classical_map) is not list
        or any(type(c) is not int for c in classical_map)
        or sorted(classical_map) != list(range(n))
    ):
        raise ValueError("complete logical-to-classical permutation required")
    circuit = qaoa_ansatz(operator, reps=1, flatten=True)
    pre = {"depth": circuit.depth(), "gates": dict(circuit.count_ops()), "qubits": n}
    # One named register, one final measurement per logical wire.
    from qiskit import ClassicalRegister

    circuit.add_register(ClassicalRegister(n, "meas"))
    circuit.measure(range(n), classical_map)
    started = time.monotonic()
    compiled = transpile(
        circuit,
        basis_gates=["u", "cx"],
        optimization_level=1,
        seed_transpiler=7,
        initial_layout=initial_layout,
        coupling_map=coupling_map,
    )
    physical = compiled.layout.final_index_layout() if compiled.layout else list(range(n))
    measured = {}
    for instruction in compiled.data:
        if instruction.operation.name == "measure":
            q = compiled.find_bit(instruction.qubits[0]).index
            c = compiled.find_bit(instruction.clbits[0]).index
            if q in measured:
                raise ValueError("duplicate physical measurement")
            measured[q] = c
    wiring = [measured[q] for q in physical]
    if wiring != classical_map or len(compiled.cregs) != 1 or compiled.cregs[0].name != "meas":
        raise ValueError("transpiled measurement layout mismatch")
    parameters = {str(p): p for p in compiled.parameters}
    if set(parameters) != {"β[0]", "γ[0]"}:
        raise ValueError("unexpected QAOA semantic parameter names")
    semantic = [parameters["β[0]"], parameters["γ[0]"]]
    buffer = io.BytesIO()
    qpy.dump(compiled, buffer)
    return (
        compiled,
        semantic,
        {
            "kind": "circuit",
            "pre_measurement": pre,
            "post_transpile": {
                "depth": compiled.depth(),
                "gates": dict(compiled.count_ops()),
                "qubits": compiled.num_qubits,
            },
            "qpy_sha256": hashlib.sha256(buffer.getvalue()).hexdigest(),
            "logical_to_physical": physical,
            "logical_to_classical": wiring,
            "register": "meas",
            "parameter_order": [str(p) for p in semantic],
            "identity_offset_normalized": offset,
            **mapping.metadata(),
            "transpile_seconds": time.monotonic() - started,
            "compiler": {
                "basis": ["u", "cx"],
                "optimization_level": 1,
                "seed": 7,
                "target": "local all-to-all; no hardware calibration",
            },
        },
    )


def sample_loss(instance, request, counts, wiring):
    """All shots enter penalized loss; original feasibility never postselects it."""
    validated = decode_b1_readouts(instance, request, counts, wiring)
    if not validated["raw_shots"]:
        raise ValueError("empty sampler result")
    if any(r["bits_index_order"] is None for r in validated["decoded_rows"]):
        raise ValueError("malformed raw bitstrings retained; loss cannot be computed")
    _, mapping = prepare_b1(instance, request)
    raw_mean = (
        math.fsum(
            request.artifact.energy(r["bits_index_order"]) * r["count"]
            for r in validated["decoded_rows"]
        )
        / validated["raw_shots"]
    )
    return validated, raw_mean, raw_mean / mapping.divisor


def b1_worker(send, payload):
    """Genuine V2 sampler only. Parent retains raw events before validation/errors."""
    journal = None
    try:
        journal = Journal(payload["journal_path"], actor="worker")
        journal.append("worker_observed", pid=os.getpid())
        if payload.get("session_barrier") is not None:
            from quantum_workload_studio.execution.session_channel import worker_barrier

            provenance = worker_barrier(payload["session_barrier"], entry_module=__name__)
            journal.append("worker_observed", pre_sdk_barrier=provenance)
        for name in [
            "OMP_NUM_THREADS",
            "OPENBLAS_NUM_THREADS",
            "MKL_NUM_THREADS",
            "RAYON_NUM_THREADS",
        ]:
            os.environ[name] = "1"
        started = time.monotonic()
        send.send({"kind": "started", "requested_threads": 1})
        import numpy as np
        from qiskit.primitives import StatevectorSampler
        from scipy.optimize import minimize

        imported = time.monotonic()
        instance = TimetableInstance.model_validate(payload["instance"])
        request = B1ResearchInput.model_validate(payload["research"])
        options = check_options(local.LocalOptions.model_validate(payload["options"]))
        _, mapping = prepare_b1(instance, request)
        local.memory_preflight(len(request.artifact.variables), options)
        if request.normalization != "ising_l1":
            raise ValueError("Bounded execution uses frozen ising_l1 normalization")
        compiled, parameters, metadata = build_circuit(mapping, options)
        initial = np.random.default_rng(options.seed).uniform(0, 2 * np.pi, size=2)
        send.send({**metadata, "initial_values": initial.tolist(), "imports_s": imported - started})
        evaluations = 0

        def objective(values):
            nonlocal evaluations
            if evaluations >= options.max_evaluations:
                raise RuntimeError("strict independent evaluation guard reached")
            seed = options.seed + evaluations
            bound = compiled.assign_parameters(dict(zip(parameters, values)))
            event = receive_evaluation(
                journal,
                evaluations,
                seed,
                options.shots,
                [float(v) for v in values],
                metadata["logical_to_classical"],
                lambda: StatevectorSampler(seed=seed).run([bound], shots=options.shots).result(),
                lambda returned: returned[0].data.meas.get_counts(),
                "real local StatevectorSampler V2",
            )
            raw = event["raw_counts"]
            send.send(event)
            if sum(raw.values()) != options.shots:
                raise ValueError("actual sampler shots differ from request")
            _, raw_mean, loss = sample_loss(
                instance, request, raw, metadata["logical_to_classical"]
            )
            send.send(
                {
                    "kind": "evaluation_loss",
                    "evaluation": evaluations,
                    "penalized_mean_unscaled": raw_mean,
                    "normalized_loss": loss,
                }
            )
            evaluations += 1
            return loss

        solve_started = time.monotonic()
        optimized = minimize(
            objective, initial, method="COBYLA", options={"maxiter": 4, "rhobeg": 0.5, "tol": 1e-3}
        )
        send.send(
            {
                "kind": "completed",
                "optimizer": {
                    "name": "SciPy COBYLA",
                    "success": bool(optimized.success),
                    "status": int(optimized.status),
                    "message": str(optimized.message),
                    "nfev": int(optimized.nfev),
                    "fun_normalized_penalized_sample_mean": float(optimized.fun),
                    "parameters_beta_gamma": optimized.x.tolist(),
                },
                "solve_s": time.monotonic() - solve_started,
                "worker_s": time.monotonic() - started,
            }
        )
    except BaseException as exc:
        try:
            if journal is not None and not journal.closed:
                journal.append("error", type=type(exc).__name__, message=str(exc))
        finally:
            send.send({"kind": "error", "type": type(exc).__name__, "message": str(exc)})
    finally:
        if journal is not None:
            journal.close()
        send.close()


class Trace:
    """Bounded online validation; supplied test events are never production output."""

    def __init__(self, instance, request, options, journal=None):
        self.instance, self.request, self.options = instance, request, options
        self.evaluations, self.rows, self.raw_counts = [], [], {}
        self.wiring = None
        self.journal = journal

    def on_event(self, event):
        # Durable raw receipt precedes every decoder, validation and aggregation call.
        if self.journal is not None:
            if event["kind"] == "samples":
                self.journal.append("result_returned", evaluation=event["evaluation"])
                self.journal.append("raw_result", **{k: v for k, v in event.items() if k != "kind"})
            elif event["kind"] == "completed":
                self.journal.append("optimizer", **event["optimizer"])
            elif event["kind"] in {"error", "circuit"}:
                self.journal.append(
                    event["kind"], **{k: v for k, v in event.items() if k != "kind"}
                )
            elif event["kind"] == "started":
                self.journal.append("worker_observed", observation=event)
            elif event["kind"] == "evaluation_loss":
                self.journal.append(
                    "evaluation_completed", **{k: v for k, v in event.items() if k != "kind"}
                )
        if event["kind"] == "circuit":
            self.wiring = event["logical_to_classical"]
        if event["kind"] != "samples":
            return
        if len(self.evaluations) >= self.options.max_evaluations:
            raise ValueError("received excess evaluation; raw event retained")
        if event["evaluation"] != len(self.evaluations):
            raise ValueError("unexpected evaluation sequence; raw event retained")
        wiring = event["logical_to_classical"]
        if self.wiring is None or wiring != self.wiring:
            raise ValueError("sample measurement wiring differs from compiled circuit")
        decoded = decode_b1_readouts(self.instance, self.request, event["raw_counts"], wiring)
        if self.journal is not None:
            self.journal.append("validated", evaluation=event["evaluation"], validation=decoded)
        self.evaluations.append({**event, "validation": decoded})
        self.rows.extend(decoded["decoded_rows"])
        for key, count in event["raw_counts"].items():
            self.raw_counts[key] = self.raw_counts.get(key, 0) + count
        # Retain invalid/malformed rows before reporting an integration failure.
        if decoded["raw_shots"] != self.options.shots:
            raise ValueError("received shot count mismatch")
        if any(r["bits_index_order"] is None for r in decoded["decoded_rows"]):
            raise ValueError("malformed sample; invalid shots retained")

    def summary(self):
        total = sum(r["count"] for r in self.rows)
        feasible = sum(r["count"] for r in self.rows if r["validation"]["feasible"])
        best = min(
            (r for r in self.rows if r["validation"]["feasible"]),
            key=lambda r: r["original_objective"],
            default=None,
        )
        return {
            "raw_counts": self.raw_counts,
            "raw_shots": total,
            "feasible_shots": feasible,
            "invalid_shots": total - feasible,
            "feasible_fraction": feasible / total if total else None,
            "invalid_fraction": (total - feasible) / total if total else None,
            "best_feasible": best,
            "decoded_rows": self.rows,
            "candidate_outcome": "feasible" if best else "no_feasible_sample",
        }


def _run_b1(
    instance, request, options, *, journal, cancel=None, started_at=None, session_barrier=None
):
    """Internal only; at most four evaluations. No reference candidate enters worker."""
    started = time.monotonic() if started_at is None else started_at
    instance = TimetableInstance.model_validate(instance.model_dump())
    request = B1ResearchInput.model_validate(request.model_dump())
    options = check_options(options)
    artifact, mapping = prepare_b1(instance, request)
    if request.normalization != "ising_l1":
        raise ValueError("Bounded execution uses frozen ising_l1 normalization")
    preflight = local.memory_preflight(len(artifact.variables), options)
    from quantum_workload_studio.classical.timetable import enumerate_solve

    reference = enumerate_solve(instance)
    trace = Trace(instance, request, options, journal)
    remaining = options.timeout_s - (time.monotonic() - started)
    if remaining <= 0:
        raise TimeoutError("whole-attempt deadline expired before spawn")
    journal.append("worker_admission_requested")
    result = local.supervise(
        {
            "journal_path": str(journal.path),
            "instance": instance.model_dump(),
            "research": request.model_dump(),
            "options": options.model_dump(),
            **({"session_barrier": session_barrier} if session_barrier is not None else {}),
        },
        options.model_copy(update={"timeout_s": remaining}),
        cancel=cancel,
        target=b1_worker,
        on_event=trace.on_event,
    )
    if result["execution_status"] != "completed":
        journal.append("interrupted", supervisor_result=result)
    samples = trace.summary()
    best = samples["best_feasible"]
    elapsed = time.monotonic() - started
    if (
        elapsed - result["cleanup_elapsed_s"] > options.timeout_s
        and result["execution_status"] == "completed"
    ):
        result["execution_status"] = "timeout"
    gap = (
        best["original_objective"] - reference.objective
        if best and reference.proven_optimal
        else None
    )
    if reference.proven_infeasible:
        samples["candidate_outcome"] = "no_feasible_original_solution"
        if best is not None:
            raise ValueError("original infeasibility proof conflicts with decoded candidate")
    return {
        "schema_version": 1,
        "kind": "internal_b1_local_qaoa_integration_smoke",
        "excluded_from_study_data": True,
        "instance_hash": instance.instance_hash(),
        "mapping": mapping.metadata(),
        "options": options.model_dump(),
        "preflight": preflight,
        **result,
        "samples": samples,
        "parent_trace": samples,
        "sample_evaluations": trace.evaluations,
        "evidence_journal_path": str(journal.path),
        "evidence": evidence_report(journal.path),
        "optimizer": next(
            (e["optimizer"] for e in result["events"] if e["kind"] == "completed"), None
        ),
        "failures": [e for e in result["events"] if e["kind"] == "error"],
        "reference": {
            "solver": "independent original enumeration",
            "status": reference.native_status,
            "objective": reference.objective,
            "proven_optimal": reference.proven_optimal,
            "proven_infeasible": reference.proven_infeasible,
        },
        "absolute_optimality_gap": gap,
        "selection_policy": "best feasible original objective across all received trace shots, not final parameters",
        "candidate_source": "real V2 samples only; no repair, fallback or oracle candidate",
        "total_elapsed_including_cleanup_s": elapsed,
        "timing_scope": "includes preflight/reference, cold spawned worker/imports, sampling and validation; cleanup separate; not HTTP/browser latency",
        "no_quantum_advantage_claim": True,
    }


def run_b1(
    instance,
    request,
    options,
    *,
    cancel=None,
    started_at=None,
    journal_path=None,
    session_barrier=None,
):
    """Private candidate only. Evidence is mandatory; no automatic rerun or recovery."""
    started = time.monotonic() if started_at is None else started_at
    # Preserve explicit pre-worker rejection even for deliberately malformed models.
    instance = TimetableInstance.model_validate(instance.model_dump())
    request = B1ResearchInput.model_validate(request.model_dump())
    options = check_options(options)
    prepare_b1(instance, request)
    if request.normalization != "ising_l1":
        raise ValueError("Bounded execution uses frozen ising_l1 normalization")
    local.memory_preflight(len(request.artifact.variables), options)
    if journal_path is None:
        journal_path = (
            Path(__file__).resolve().parents[3] / "evidence/local-b1-attempts" / str(uuid.uuid4())
        )
    journal = Journal.create(
        journal_path,
        {
            "instance_sha256": instance.instance_hash(),
            "artifact_sha256": request.artifact_sha256,
            "research": request.model_dump(),
            "instance": instance.model_dump(),
            "options": options.model_dump(),
            "evidence_origin": "internal execution observations; synthetic sources stay labelled",
            "evidence_mode": "execution",
        },
    )
    try:
        journal.append("requested", initialization_seed=options.seed)
        result = _run_b1(
            instance,
            request,
            options,
            journal=journal,
            cancel=cancel,
            started_at=started,
            **({"session_barrier": session_barrier} if session_barrier is not None else {}),
        )
        if result["execution_status"] == "completed":
            journal.append("attempt_completed", execution_status=result["execution_status"])
        return assemble_report(result, evidence_report(journal.path))
    except BaseException as exc:
        if not journal.closed:
            journal.append("error", type=type(exc).__name__, message=str(exc))
        raise
    finally:
        journal.close()
