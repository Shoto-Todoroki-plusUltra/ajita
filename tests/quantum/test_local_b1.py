"""3B-S tests use algebra and explicitly injected events, never real shots."""

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from quantum_workload_studio.execution import local, local_b1
from quantum_workload_studio.execution.research_mapping import (
    B1ResearchInput,
    artifact_digest,
    prepare_b1,
)
from quantum_workload_studio.models.timetable import TimetableInstance
from quantum_workload_studio.qubo.timetable import compile_qubo, direct_energy

ROOT = Path(__file__).resolve().parents[2]


def inputs(name="B0", normalization="ising_l1", scale=1.0):
    instance = TimetableInstance.model_validate_json(
        (ROOT / f"examples/research_mapping/{name}.json").read_text()
    )
    q = compile_qubo(instance, scale=scale)
    return instance, B1ResearchInput(
        schema_version=1,
        artifact=q,
        artifact_sha256=artifact_digest(q),
        normalization=normalization,
    )


@pytest.mark.parametrize("name", ["B0", "B1", "N0"])
@pytest.mark.parametrize("normalization", ["none", "ising_l1"])
@pytest.mark.parametrize("scale", [0.25, 1.0, 7.0])
def test_basis_parity_before_shots(name, normalization, scale):
    from qiskit.quantum_info import Statevector

    i, r = inputs(name, normalization, scale)
    q, m = prepare_b1(i, r)
    op, offset = m.sparse_operator()
    assert offset == m.basis.offset / m.divisor
    for k in range(2 ** len(q.variables)):
        bits = [(k >> j) & 1 for j in range(len(q.variables))]
        direct = direct_energy(i, q, bits)
        assert q.energy(bits) == direct
        expectation = Statevector.from_int(k, 2 ** len(q.variables)).expectation_value(op)
        assert abs(expectation.imag) <= 1e-10
        assert expectation.real + offset == pytest.approx(direct / m.divisor, abs=1e-10, rel=1e-12)


def test_real_compiler_nonidentity_wiring_no_sampler():
    import numpy as np
    from qiskit.quantum_info import Statevector

    i, r = inputs("B1")
    _, m = prepare_b1(i, r)
    opts = local_b1.smoke_options()
    logical_map = [2, 0, 7, 1, 6, 3, 5, 4]
    compiled, parameters, record = local_b1.build_circuit(
        m,
        opts,
        initial_layout=list(reversed(range(8))),
        classical_map=logical_map,
        coupling_map=[[a, b] for a in range(8) for b in range(8) if abs(a - b) == 1],
    )
    assert record["logical_to_physical"] != list(range(8))
    assert record["logical_to_classical"] == logical_map
    assert record["parameter_order"] == ["β[0]", "γ[0]"]
    # Numeric state-vector equality for the actual QAOA circuit under routing,
    # still no measurement or random sampling execution.
    plain, plain_parameters, _ = local_b1.build_circuit(m, opts)
    values = [0.31, 0.73]
    state = Statevector.from_instruction(
        compiled.assign_parameters(dict(zip(parameters, values))).remove_final_measurements(
            inplace=False
        )
    )
    reference = Statevector.from_instruction(
        plain.assign_parameters(dict(zip(plain_parameters, values))).remove_final_measurements(
            inplace=False
        )
    )
    layout = record["logical_to_physical"]
    for k in range(256):
        physical_k = sum(((k >> j) & 1) << layout[j] for j in range(8))
        assert np.isclose(state.data[physical_k], reference.data[k], atol=1e-10)
    # Non-palindromic feasible vector reconstructed through this real wiring.
    bits = [1, 0, 0, 0, 0, 1, 0, 0]
    classical = [0] * 8
    for j, c in enumerate(record["logical_to_classical"]):
        classical[c] = bits[j]
    display = "".join(map(str, reversed(classical)))
    validated, mean, loss = local_b1.sample_loss(i, r, {display: 3}, logical_map)
    assert validated["best_feasible"]["bits_index_order"] == bits
    assert mean == 1 and loss == pytest.approx(1 / m.divisor)
    assert validated["source"].startswith("supplied readout")


def test_loss_uses_invalid_shots_and_offset():
    i, r = inputs()
    counts = {"1001": 1, "0000": 3}  # original feasible cost 1; invalid zero energy 12
    decoded, mean, scaled = local_b1.sample_loss(i, r, counts, list(range(4)))
    assert decoded["feasible_shots"] == 1 and decoded["invalid_shots"] == 3
    assert mean == (1 + 3 * 12) / 4
    assert scaled == pytest.approx(mean / prepare_b1(i, r)[1].divisor)
    with pytest.raises(ValueError, match="malformed"):
        local_b1.sample_loss(i, r, {"bad": 1}, list(range(4)))
    with pytest.raises(ValueError, match="empty"):
        local_b1.sample_loss(i, r, {}, list(range(4)))


def fixture_event(counts, evaluation=0, wiring=None):
    return {
        "kind": "samples",
        "evaluation": evaluation,
        "raw_counts": counts,
        "logical_to_classical": list(range(4)) if wiring is None else wiring,
        "source": "synthetic unit-test event; not measured",
    }


def test_trace_keeps_malformed_invalid_and_partial_events():
    i, r = inputs()
    trace = local_b1.Trace(i, r, local_b1.smoke_options().model_copy(update={"shots": 4}))
    trace.on_event({"kind": "circuit", "logical_to_classical": list(range(4))})
    with pytest.raises(ValueError, match="malformed"):
        trace.on_event(fixture_event({"1001": 1, "0000": 2, "bad": 1}))
    s = trace.summary()
    assert s["raw_shots"] == 4 and s["feasible_shots"] == 1 and s["invalid_shots"] == 3
    assert s["raw_counts"]["bad"] == 1
    assert s["best_feasible"]["original_objective"] == 1
    assert len(trace.evaluations) == 1


def test_trace_budget_sequence_and_wiring_fail_closed():
    i, r = inputs()
    trace = local_b1.Trace(i, r, local_b1.smoke_options().model_copy(update={"shots": 1}))
    with pytest.raises(ValueError, match="wiring"):
        trace.on_event(fixture_event({"0000": 1}))
    trace.on_event({"kind": "circuit", "logical_to_classical": list(range(4))})
    with pytest.raises(ValueError, match="sequence"):
        trace.on_event(fixture_event({"0000": 1}, evaluation=1))
    with pytest.raises(ValueError, match="wiring"):
        trace.on_event(fixture_event({"0000": 1}, wiring=list(reversed(range(4)))))
    for e in range(4):
        trace.on_event(fixture_event({"0000": 1}, evaluation=e))
    with pytest.raises(ValueError, match="excess"):
        trace.on_event(fixture_event({"0000": 1}, evaluation=4))
    assert trace.summary()["raw_shots"] == 4 and trace.summary()["best_feasible"] is None


@pytest.mark.parametrize(
    "update",
    [
        {"shots": 65},
        {"max_evaluations": 5},
        {"seed": 1},
        {"transpiler_seed": 1},
        {"optimization_level": 2},
        {"timeout_s": 21.0},
        {"memory_limit_mb": 1024},
        {"backend": "aer"},
        {"reps": 2},
    ],
)
def test_caps(update):
    with pytest.raises(ValueError):
        local_b1.check_options(local_b1.smoke_options().model_copy(update=update))


@pytest.mark.parametrize(
    "change", ["hash", "encoding", "source", "offset", "zero", "memory", "normalization"]
)
def test_denial_before_worker(monkeypatch, change):
    i, r = inputs("N1" if change == "zero" else "B0", "none" if change == "zero" else "ising_l1")
    options = local_b1.smoke_options()

    def forbidden(*args, **kwargs):
        pytest.fail("must not reach worker admission")

    monkeypatch.setattr(local, "supervise", forbidden)
    if change == "hash":
        r.artifact_sha256 = "0" * 64
    if change == "encoding":
        # Deliberately unsafe, test-only malformed models: model_copy skips
        # validation. Production inputs must never be constructed this way.
        malformed_artifact = r.artifact.model_copy(update={"encoding_version": 99})
        r = r.model_copy(update={"artifact": malformed_artifact})
    if change == "source":
        r.artifact.source_instance_hash = "0" * 64
    if change == "offset":
        r.artifact.offset += 1
        r.artifact_sha256 = artifact_digest(r.artifact)
    if change == "memory":
        options = options.model_copy(update={"memory_limit_mb": 64})
    if change == "normalization":
        r.normalization = "none"
    expected = ValidationError if change == "encoding" else ValueError
    with pytest.raises(expected, match="encoding_version" if change == "encoding" else None):
        local_b1.run_b1(i, r, options)


def test_encoding_version_assignment_rejected_immediately():
    _, request = inputs()
    with pytest.raises(ValidationError, match="encoding_version") as rejected:
        request.artifact.encoding_version = 99
    assert rejected.value.errors()[0]["loc"] == ("encoding_version",)
    assert rejected.value.errors()[0]["type"] == "literal_error"


@pytest.mark.parametrize(
    "name,counts,outcome",
    [
        ("B0", {"1001": 1, "0000": 3}, "feasible"),
        ("B0", {"0000": 4}, "no_feasible_sample"),
        ("N0", {"11": 2, "00": 2}, "no_feasible_original_solution"),
    ],
)
def test_injected_runner_summary_not_quantum_execution(monkeypatch, name, counts, outcome):
    # Explicitly label the existing parent-only supplied-event fixture synthetic.
    original_create = local_b1.Journal.create

    def synthetic_create(path, metadata):
        return original_create(path, {**metadata, "evidence_mode": "synthetic"})

    monkeypatch.setattr(local_b1.Journal, "create", synthetic_create)
    i, r = inputs(name)
    options = local_b1.smoke_options().model_copy(update={"shots": 4})
    n = len(r.artifact.variables)

    def injected(payload, worker_options, *, target, on_event, **kwargs):
        assert "assignment" not in payload and target is local_b1.b1_worker
        assert worker_options.timeout_s <= 20
        events = [
            {"kind": "circuit", "logical_to_classical": list(range(n))},
            fixture_event(counts, wiring=list(range(n))),
            {
                "kind": "completed",
                "optimizer": {"success": False, "message": "synthetic test only"},
            },
        ]
        for e in events:
            on_event(e)
        return {
            "events": events,
            "execution_status": "completed",
            "cleanup_elapsed_s": 0.0,
            "worker_alive_after_cleanup": False,
        }

    monkeypatch.setattr(local, "supervise", injected)
    result = local_b1.run_b1(i, r, options)
    assert result["samples"]["candidate_outcome"] == outcome
    assert result["optimizer"]["success"] is False
    assert result["samples"]["raw_shots"] == 4
    if outcome == "feasible":
        assert result["samples"]["best_feasible"]["original_objective"] == 1
        assert result["absolute_optimality_gap"] == 0
    else:
        assert (
            result["samples"]["best_feasible"] is None and result["absolute_optimality_gap"] is None
        )


def test_lazy_classical_imports():
    code = "from quantum_workload_studio.execution import local_b1; from quantum_workload_studio.api.app import app; import sys; assert not any(n.startswith(('qiskit','numpy','scipy')) for n in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def nonquantum_wait(send, payload):
    send.send({"kind": "started", "source": "lifecycle test, no quantum work"})
    time.sleep(5)


@pytest.mark.parametrize("mode", ["timeout", "cancel"])
def test_b1_parent_reuses_supervised_cleanup(monkeypatch, mode):
    original = local.supervise

    def injected(payload, options, **kwargs):
        return original({}, options, target=nonquantum_wait, cancel=kwargs.get("cancel"))

    monkeypatch.setattr(local, "supervise", injected)
    i, r = inputs()
    options = local_b1.smoke_options().model_copy(
        update={"timeout_s": 0.5 if mode == "timeout" else 5.0}
    )
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    if mode == "cancel":
        timer.start()
    try:
        result = local_b1.run_b1(i, r, options, cancel=cancel)
    finally:
        timer.cancel()
    assert result["execution_status"] == ("timeout" if mode == "timeout" else "cancelled")
    assert not result["worker_alive_after_cleanup"]
    assert result["samples"]["raw_shots"] == 0 and result["samples"]["best_feasible"] is None
    assert result["optimizer"] is None
