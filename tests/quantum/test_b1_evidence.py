"""Synthetic execution events only; no sampler and no real optimization worker."""

import json
import multiprocessing as mp
from pathlib import Path

import pytest

from quantum_workload_studio.execution import local, local_b1
from quantum_workload_studio.execution.b1_journal import (
    Journal,
    evidence_report,
    failure_report,
    read_journal,
    receive_evaluation,
)
from quantum_workload_studio.execution.research_mapping import B1ResearchInput, artifact_digest
from quantum_workload_studio.models.timetable import TimetableInstance
from quantum_workload_studio.qubo.timetable import compile_qubo

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def setup(tmp_path):
    instance = TimetableInstance.model_validate_json(
        (ROOT / "examples/research_mapping/B0.json").read_text()
    )
    artifact = compile_qubo(instance)
    request = B1ResearchInput(
        schema_version=1,
        artifact=artifact,
        artifact_sha256=artifact_digest(artifact),
        normalization="ising_l1",
    )
    options = local_b1.smoke_options().model_copy(update={"shots": 4})
    journal = Journal.create(
        tmp_path / "journal",
        {
            "instance_sha256": instance.instance_hash(),
            "artifact_sha256": request.artifact_sha256,
            "options": options.model_dump(),
            "evidence_origin": "SYNTHETIC TEST ONLY",
        },
    )
    journal.append("requested", initialization_seed=options.seed)
    trace = local_b1.Trace(instance, request, options, journal)
    trace.on_event({"kind": "circuit", "logical_to_classical": list(range(4))})
    yield journal, trace
    journal.close()


def event(counts=None, evaluation=0):
    return {
        "kind": "samples",
        "source": "SYNTHETIC TEST ONLY",
        "evaluation": evaluation,
        "seed": 900001 + evaluation,
        "parameters_beta_gamma": [0.1, 0.2],
        "logical_to_classical": list(range(4)),
        "raw_counts": {"1001": 1, "0000": 3} if counts is None else counts,
    }


# Independently specified expectations, not calculated from the implementation.
FAILURES = [
    ("before_admission", "no_sampler_invocation_established", 0, 0),
    ("before_invocation", "no_sampler_invocation_established", 0, 0),
    ("after_invocation", "invocation_may_have_started_outcome_unknown", 0, 0),
    ("after_return_before_record", "result_returned_receipt_not_recorded", 0, 0),
    ("after_record_before_decode", "returned_result_observed_and_recorded", 4, 0),
    ("during_decode", "returned_result_observed_and_recorded", 4, 0),
    ("during_validation", "returned_result_observed_and_recorded", 4, 0),
    ("optimizer_callback", "returned_result_observed_and_recorded", 4, 4),
    ("aggregation", "returned_result_observed_and_recorded", 4, 4),
    ("report_generation", "returned_result_observed_and_recorded", 4, 4),
    ("timeout_cancel", "returned_result_observed_and_recorded", 4, 4),
    ("journal_write_failure", "result_returned_receipt_not_recorded", 0, 0),
]


@pytest.mark.parametrize("stage,state,shots,decoded", FAILURES)
def test_failure_prefixes(setup, monkeypatch, stage, state, shots, decoded):
    journal, trace = setup
    raw_event = event()
    if stage in {"after_invocation", "after_return_before_record", "journal_write_failure"}:
        journal.append("invocation_intent", evaluation=0)
    if stage in {"after_return_before_record", "journal_write_failure"}:
        journal.append("result_returned", evaluation=0)
    if stage == "journal_write_failure":
        import quantum_workload_studio.execution.b1_journal as module

        with monkeypatch.context() as patch:
            patch.setattr(
                module.os,
                "write",
                lambda *args: (_ for _ in ()).throw(OSError("synthetic disk full")),
            )
            with pytest.raises(OSError, match="disk full"):
                journal.append("raw_result", **{k: v for k, v in raw_event.items() if k != "kind"})
    elif shots:
        if stage == "after_record_before_decode":
            journal.append("raw_result", **{k: v for k, v in raw_event.items() if k != "kind"})
        elif stage in {"during_decode", "during_validation"}:
            from quantum_workload_studio.execution import research_mapping

            target, name = (
                (local_b1, "decode_b1_readouts")
                if stage == "during_decode"
                else (research_mapping, "decode")
            )
            with monkeypatch.context() as patch:
                patch.setattr(
                    target, name, lambda *a, **kw: (_ for _ in ()).throw(RuntimeError(stage))
                )
                with pytest.raises(RuntimeError, match=stage):
                    trace.on_event(raw_event)
        else:
            trace.on_event(raw_event)
            if stage == "aggregation":
                monkeypatch.setattr(
                    trace, "summary", lambda: (_ for _ in ()).throw(ValueError(stage))
                )
                with pytest.raises(ValueError, match=stage):
                    trace.summary()
            elif stage == "optimizer_callback":
                journal.append("optimizer", success=False, message="SYNTHETIC callback failure")
            elif stage == "timeout_cancel":
                journal.append("interrupted", reason="SYNTHETIC timeout/cancellation")
            elif stage == "report_generation":
                with pytest.raises(TypeError):
                    json.dumps({"unsupported": object()})
    report = failure_report(journal.path, RuntimeError("SYNTHETIC " + stage))
    evidence = report["evidence"]
    assert evidence["sampling_evidence_state"] == state
    assert evidence["recorded_received_shots"] == shots
    assert evidence["decoded_shots"] == decoded
    assert evidence["verified_feasible_shots"] == (1 if decoded else 0)
    assert evidence["evidence_completeness"] == "partial"
    assert evidence["final_parameter_result"] is None
    assert evidence["optimizer_convergence_verified"] is None
    assert "actual_sampling_observed" not in report


def test_fake_receipt_boundary_and_complete_status(setup):
    journal, trace = setup
    # Separate actor streams: actual integration does this across processes.
    worker = Journal(journal.path, "worker")
    calls = []

    def fake_invoke():
        calls.append("SYNTHETIC")
        return {"1001": 1, "0000": 3}

    try:
        raw = receive_evaluation(
            worker,
            0,
            900001,
            4,
            [0.1, 0.2],
            list(range(4)),
            fake_invoke,
            lambda x: x,
            "SYNTHETIC TEST ONLY",
        )
        trace.on_event(raw)
        journal.append("evaluation_completed", evaluation=0)
        journal.append("optimizer", success=False, message="synthetic evaluation cap")
        journal.append("attempt_completed", execution_status="completed")
    finally:
        worker.close()
    evidence = evidence_report(journal.path)
    assert calls == ["SYNTHETIC"]
    assert evidence["recorded_received_shots"] == 4  # Not 8 from two streams.
    assert evidence["evidence_completeness"] == "complete"
    assert not evidence["failures"]
    assert evidence["best_verified_feasible_across_trace"]["original_objective"] == 1
    assert evidence["optimizer_reported"]["success"] is False


@pytest.mark.parametrize(
    "point,state",
    [
        ("invoke", "invocation_may_have_started_outcome_unknown"),
        ("extract", "result_returned_receipt_not_recorded"),
    ],
)
def test_fake_sampler_failure_boundary(setup, point, state):
    journal, _ = setup
    worker = Journal(journal.path, "worker")

    def fail(*args):
        raise RuntimeError("SYNTHETIC interruption")

    try:
        with pytest.raises(RuntimeError):
            receive_evaluation(
                worker,
                0,
                900001,
                4,
                [0.1, 0.2],
                list(range(4)),
                fail if point == "invoke" else lambda: {},
                fail if point == "extract" else lambda x: x,
                "SYNTHETIC",
            )
    finally:
        worker.close()
    assert evidence_report(journal.path)["sampling_evidence_state"] == state


@pytest.mark.parametrize(
    "counts,expected",
    [
        ({"bad": 4}, 4),
        ({"1001": 3}, 3),
        ({"1001": "4"}, 0),
        ({}, 0),
    ],
)
def test_malformed_and_inconsistent_records_preserved(setup, counts, expected):
    journal, trace = setup
    with pytest.raises((ValueError, TypeError)):
        trace.on_event(event(counts))
    evidence = evidence_report(journal.path)
    assert evidence["recorded_received_shots"] == expected
    assert len([e for e in evidence["events"] if e["kind"] == "raw_result"]) == 1
    assert not evidence["evidence_completeness"] == "complete"


@pytest.mark.parametrize("kind", ["raw_result", "invocation_intent"])
def test_duplicate_identity_never_double_counts(setup, kind):
    journal, _ = setup
    data = {k: v for k, v in event().items() if k != "kind"}
    journal.append(kind, **data)
    journal.append(kind, **data)
    evidence = evidence_report(journal.path)
    assert evidence["recorded_received_shots"] == (4 if kind == "raw_result" else 0)
    assert any("duplicate" in f["message"] for f in evidence["failures"])


def test_truncation_retains_valid_prefix_and_diagnostics(setup):
    journal, trace = setup
    trace.on_event(event())
    journal.close()
    with journal.file.open("ab") as stream:
        stream.write(b'{"schema_version":')
    evidence = evidence_report(journal.path)
    assert evidence["recorded_received_shots"] == 4
    assert evidence["verified_feasible_shots"] == 1
    assert any("truncated" in f["message"] for f in evidence["failures"])


def test_wrong_event_order_and_contradictory_completion(setup):
    journal, _ = setup
    journal.append("validated", evaluation=0, validation={})
    journal.append("attempt_completed", execution_status="completed")
    evidence = evidence_report(journal.path)
    assert evidence["evidence_completeness"] == "partial"
    assert any("without recorded raw" in f["message"] for f in evidence["failures"])
    assert any("completion assertion" in f["message"] for f in evidence["failures"])


def test_no_feasible_samples_and_trace_best_not_final(setup):
    journal, trace = setup
    trace.on_event(event({"0000": 4}))
    assert evidence_report(journal.path)["best_verified_feasible_across_trace"] is None
    trace.on_event(event({"1001": 1, "0000": 3}, evaluation=1))
    trace.on_event(event({"0000": 4}, evaluation=2))
    evidence = evidence_report(journal.path)
    assert evidence["recorded_received_shots"] == 12
    assert evidence["best_verified_feasible_across_trace"]["original_objective"] == 1
    assert evidence["final_parameter_result"] is None


def test_unsupported_status_and_absent_journal_are_unknown(setup, tmp_path):
    journal, _ = setup
    with pytest.raises(ValueError, match="unsupported"):
        journal.append("quantum_advantage_proven")
    evidence = failure_report(tmp_path / "missing", RuntimeError("SYNTHETIC"))["evidence"]
    assert evidence["sampling_evidence_state"] == "unknown_journal_unavailable"
    assert evidence["recorded_received_shots"] is None


def nonquantum_journal_worker(send, payload):
    """Explicitly no quantum work: persisted readout followed by exit or wait."""
    import time

    journal = Journal(payload["journal_path"], "worker")
    journal.append("invocation_intent", evaluation=0, source="SYNTHETIC")
    journal.append("result_returned", evaluation=0, source="SYNTHETIC")
    journal.append("raw_result", **{k: v for k, v in event().items() if k != "kind"})
    journal.close()
    send.send({"kind": "started", "source": "SYNTHETIC nonquantum worker"})
    time.sleep(5)


@pytest.mark.parametrize("mode", ["timeout", "cancel"])
def test_nonquantum_process_cleanup_keeps_durable_receipt(setup, mode):
    journal, _ = setup
    cancel = mp.get_context("spawn").Event()

    def seen(_):
        if mode == "cancel":
            cancel.set()

    result = local.supervise(
        {"journal_path": str(journal.path)},
        local_b1.smoke_options().model_copy(update={"timeout_s": 3.0}),
        target=nonquantum_journal_worker,
        cancel=cancel,
        on_event=seen,
    )
    assert result["execution_status"] == ("cancelled" if mode == "cancel" else "timeout")
    assert not result["worker_alive_after_cleanup"]
    assert evidence_report(journal.path)["recorded_received_shots"] == 4


def test_no_rerun_exclusive_journal_and_stream(setup):
    journal, _ = setup
    with pytest.raises(FileExistsError):
        Journal.create(journal.path, {})
    with pytest.raises(FileExistsError):
        Journal(journal.path)
    metadata, events, errors = read_journal(journal.path)
    assert metadata["evidence_origin"] == "SYNTHETIC TEST ONLY" and events and not errors
