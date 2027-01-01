"""Synthetic closeout regressions only. Never import or execute the smoke harness."""

import copy
import hashlib
import json
import time
from pathlib import Path

import pytest

from quantum_workload_studio.execution import local, local_b1
from quantum_workload_studio.execution.b1_journal import (
    Journal,
    approved_predecessor,
    assemble_report,
    canonical,
    evidence_report,
    failure_report,
    persist_result,
)
from quantum_workload_studio.execution.b1_provenance import (
    admit_predecessor,
    digest,
    seal_report,
    verify_candidate,
)
from quantum_workload_studio.execution.research_mapping import (
    B1ResearchInput,
    artifact_digest,
    decode_b1_readouts,
)
from quantum_workload_studio.models.timetable import TimetableInstance
from quantum_workload_studio.qubo.timetable import compile_qubo

ROOT = Path(__file__).resolve().parents[2]


def inputs():
    instance = TimetableInstance.model_validate_json(
        (ROOT / "examples/research_mapping/B0.json").read_text()
    )
    q = compile_qubo(instance)
    return instance, B1ResearchInput(
        schema_version=1, artifact=q, artifact_sha256=artifact_digest(q), normalization="ising_l1"
    )


def raw(evaluation=0, counts=None):
    return {
        "evaluation": evaluation,
        "raw_counts": counts or {"1001": 1, "0000": 3},
        "logical_to_classical": [0, 1, 2, 3],
        "source": "SYNTHETIC CLOSEOUT TEST",
    }


def create(path, mode="execution"):
    instance, request = inputs()
    options = local_b1.smoke_options().model_copy(update={"shots": 4})
    parent = Journal.create(
        path,
        {
            "options": options.model_dump(),
            "evidence_mode": mode,
            "evidence_origin": "SYNTHETIC EXECUTION-SHAPED TEST RECORD",
            "instance_sha256": instance.instance_hash(),
            "artifact_sha256": request.artifact_sha256,
        },
    )
    parent.append("requested")
    return parent, Journal(path, "worker")


def worker_prefix(worker, evaluation, stage="complete"):
    worker.append("invocation_intent", evaluation=evaluation)
    if stage == "intent":
        return
    worker.append("result_returned", evaluation=evaluation)
    if stage == "returned":
        return
    worker.append("raw_result", **raw(evaluation))


def validate(parent, evaluation):
    instance, request = inputs()
    parent.append("result_returned", evaluation=evaluation)
    parent.append("raw_result", **raw(evaluation))
    parent.append(
        "validated",
        evaluation=evaluation,
        validation=decode_b1_readouts(instance, request, raw()["raw_counts"], [0, 1, 2, 3]),
    )


# Expected counts are fixed before execution, independently of reconciliation.
@pytest.mark.parametrize(
    "stage,received,decoded,unresolved,unknown",
    [
        ("none", 4, 4, [], []),
        ("intent", 4, 4, [1], [1]),
        ("returned", 4, 4, [1], [1]),
        ("raw", 8, 4, [1], []),
        ("validated", 8, 8, [1], []),
        ("complete", 8, 8, [], []),
    ],
)
def test_every_observed_evaluation_reconciled(
    tmp_path, stage, received, decoded, unresolved, unknown
):
    p, w = create(tmp_path / "journal")
    try:
        worker_prefix(w, 0)
        validate(p, 0)
        p.append("evaluation_completed", evaluation=0)
        if stage != "none":
            worker_prefix(w, 1, stage)
            if stage in {"validated", "complete"}:
                validate(p, 1)
            if stage == "complete":
                p.append("evaluation_completed", evaluation=1)
        p.append("attempt_completed", execution_status="completed")
        evidence = evidence_report(p.path)
        assert evidence["evidence_completeness"] == ("partial" if unresolved else "complete")
        assert evidence["recorded_received_shots"] == received
        assert evidence["decoded_shots"] == decoded
        assert evidence["unresolved_evaluation_ids"] == unresolved
        assert evidence["unknown_receipt_evaluation_ids"] == unknown
        assert evidence["best_verified_feasible_across_trace"]["original_objective"] == 1
        assert bool(evidence["failures"]) == bool(unresolved)
        (tmp_path / "observed.json").write_text(json.dumps(evidence, indent=2) + "\n")
    finally:
        p.close()
        w.close()


@pytest.mark.parametrize("identity", [True, -1, 4, "0", None])
def test_invalid_completion_identity_rejected(tmp_path, identity):
    p, w = create(tmp_path / "journal")
    try:
        worker_prefix(w, 0)
        validate(p, 0)
        p.append("evaluation_completed", evaluation=identity)
        p.append("attempt_completed", execution_status="completed")
        e = evidence_report(p.path)
        assert e["recorded_received_shots"] == e["decoded_shots"] == 4
        assert e["unresolved_evaluation_ids"] == [0]
        assert e["evidence_completeness"] == "partial"
        assert any(f["message"] == "invalid evaluation identity" for f in e["failures"])
    finally:
        p.close()
        w.close()


@pytest.mark.parametrize(
    "defect",
    ["duplicate_completion", "conflicting_parent", "failed_terminal", "malformed_validation"],
)
def test_contradictions_preserve_earlier_receipts(tmp_path, defect):
    p, w = create(tmp_path / "journal")
    try:
        worker_prefix(w, 0)
        if defect == "conflicting_parent":
            p.append("raw_result", **raw(counts={"0000": 4}))
        if defect == "malformed_validation":
            p.append("validated", evaluation=0, validation={"decoded_rows": [None]})
        else:
            validate(p, 0)
        p.append("evaluation_completed", evaluation=0)
        if defect == "duplicate_completion":
            p.append("evaluation_completed", evaluation=0)
        p.append(
            "attempt_completed",
            execution_status="error" if defect == "failed_terminal" else "completed",
        )
        e = evidence_report(p.path)
        assert e["recorded_received_shots"] == 4 and e["evidence_completeness"] == "partial"
        assert e["failures"]
    finally:
        p.close()
        w.close()


@pytest.mark.parametrize("mode,expected", [("synthetic", "complete"), ("execution", "partial")])
def test_parent_only_support_is_explicit(tmp_path, mode, expected):
    p, w = create(tmp_path / "journal", mode)
    try:
        validate(p, 0)
        p.append("evaluation_completed", evaluation=0)
        p.append("attempt_completed", execution_status="completed")
        e = evidence_report(p.path)
        assert e["evidence_completeness"] == expected
        if mode == "synthetic":
            assert (
                e["recorded_received_shots"]
                == e["parent_delivered_shots"]
                == e["decoded_shots"]
                == 4
            )
        else:
            # A parent-only execution claim has no worker-confirmed durable receipt.
            assert (
                e["recorded_received_shots"]
                == e["parent_delivered_shots"]
                == e["decoded_shots"]
                == 0
            )
            assert e["persisted_parent_receipt_claims"]

    finally:
        p.close()
        w.close()


def nonquantum_undelivered_worker(send, payload):
    """Persist a synthetic receipt, omit sample delivery, then wait for cleanup."""
    journal = Journal(payload["journal_path"], "worker")
    worker_prefix(journal, 0)
    journal.close()
    send.send({"kind": "started", "source": "SYNTHETIC NONQUANTUM"})
    time.sleep(5)


def test_actual_runner_reconciles_undelivered_receipt(tmp_path, monkeypatch):
    supervise = local.supervise

    def synthetic_target(payload, options, **kwargs):
        return supervise(
            payload, options, target=nonquantum_undelivered_worker, on_event=kwargs["on_event"]
        )

    monkeypatch.setattr(local, "supervise", synthetic_target)
    instance, request = inputs()
    result = local_b1.run_b1(
        instance,
        request,
        local_b1.smoke_options().model_copy(update={"shots": 4, "timeout_s": 1.0}),
        journal_path=tmp_path / "journal",
    )
    assert result["execution_status"] == "timeout"
    assert not result["worker_alive_after_cleanup"]
    assert result["parent_trace"]["raw_shots"] == 0
    samples, evidence = result["samples"], result["evidence"]
    assert samples["raw_shots"] == evidence["recorded_received_shots"] == 4
    assert (
        samples["decoded_shots"]
        == samples["invalid_shots"]
        == samples["feasible_shots"]
        == samples["parent_delivered_shots"]
        == 0
    )
    assert samples["unvalidated_recorded_shots"] == 4
    assert evidence["unresolved_evaluation_ids"] == [0]
    assert samples["best_feasible"] is None
    failed = failure_report(
        tmp_path / "journal", RuntimeError("SYNTHETIC final report interruption")
    )
    assert failed["samples"] == samples
    assert not approved_predecessor(result)
    (tmp_path / "runner-result.json").write_text(json.dumps(result, indent=2) + "\n")


def minimal_manifest(root):
    (root / "src").mkdir(parents=True)
    file = root / "src/test.txt"
    file.write_text("synthetic provenance input\n")
    m = {
        "schema_version": 1,
        "kind": "ajita_public_source",
        "public_baseline_commit": "5b5a6e49c2509018dca2fe072933cafe1d9f0644",
        "files": [{"path": "src/test.txt", "bytes": file.stat().st_size, "sha256": digest(file)}],
    }
    m["candidate_id"] = hashlib.sha256(canonical(m)).hexdigest()
    (root / "SOURCE_MANIFEST.json").write_text(json.dumps(m, indent=2))
    return m


@pytest.mark.parametrize("change", ["source", "manifest", "extra"])
def test_provenance_bound_without_ancestor_git(tmp_path, change):
    root = tmp_path / "candidate"
    manifest = minimal_manifest(root)
    assert verify_candidate(root)["candidate_id"] == manifest["candidate_id"]
    assert verify_candidate(root)["source_commit"] is None
    if change == "source":
        (root / "src/test.txt").write_text("changed")
    elif change == "manifest":
        manifest["public_baseline_commit"] = "wrong"
        (root / "SOURCE_MANIFEST.json").write_text(json.dumps(manifest))
    else:
        (root / "src/unapproved.py").write_text("pass\n")
    with pytest.raises(ValueError, match="candidate"):
        verify_candidate(root)


def admission_fixture(tmp_path):
    root = tmp_path / "candidate"
    minimal_manifest(root)
    output = tmp_path / "output"
    p, w = create(output / "B0-journal")
    try:
        worker_prefix(w, 0)
        validate(p, 0)
        p.append("evaluation_completed", evaluation=0)
        p.append("optimizer", success=False, message="SYNTHETIC nonconvergence")
        p.append("attempt_completed", execution_status="completed")
        evidence = evidence_report(p.path)
    finally:
        p.close()
        w.close()
    result = assemble_report(
        {
            "execution_status": "completed",
            "failures": [],
            "reference": {"proven_optimal": True, "objective": 1},
            "fixture": "B0",
            "fixture_sha256": "synthetic-fixture-hash",
            "options": evidence["attempt"]["options"],
            "worker_alive_after_cleanup": False,
            "worker_exitcode": 0,
            "forced_cleanup": False,
            "instance_hash": evidence["attempt"]["instance_sha256"],
            "mapping": {"artifact_sha256": evidence["attempt"]["artifact_sha256"]},
            "provenance": {"source_candidate": verify_candidate(root)},
        },
        evidence,
    )
    return root, output, result


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "incomplete",
        "integrity",
        "status",
        "summary",
        "unsealed",
        "forced_cleanup",
        "no_feasible",
        "candidate",
    ],
)
def test_b0_admission_fails_closed(tmp_path, change):
    root, output, result = admission_fixture(tmp_path)
    if change == "incomplete":
        result["evidence"]["unresolved_evaluation_ids"] = [1]
    elif change == "integrity":
        result["evidence"]["failures"] = [{"message": "SYNTHETIC integrity failure"}]
    elif change == "status":
        result["execution_status"] = "timeout"
    elif change == "summary":
        result["samples"]["raw_shots"] = 99
    elif change == "forced_cleanup":
        result["forced_cleanup"] = True
    elif change == "no_feasible":
        result["samples"]["best_feasible"] = None
    elif change == "candidate":
        result["provenance"]["source_candidate"]["candidate_id"] = "wrong"
    persist_result(output / "B0-result.json", result)
    if change != "unsealed":
        seal_report(root, output, "B0")
    if change == "none":
        accepted = admit_predecessor(root, output, result["options"], result["fixture_sha256"])
        assert accepted["samples"]["best_feasible"]["original_objective"] == 1
        assert accepted["evidence"]["optimizer_reported"]["success"] is False
    else:
        with pytest.raises((ValueError, FileNotFoundError)):
            admit_predecessor(root, output, result["options"], result["fixture_sha256"])


def test_report_write_failure_cannot_modify_journal(tmp_path, monkeypatch):
    root, output, result = admission_fixture(tmp_path)
    files = list((output / "B0-journal").iterdir())
    before = {p.name: digest(p) for p in files}
    import quantum_workload_studio.execution.b1_journal as module

    with monkeypatch.context() as patch:
        patch.setattr(
            module.os,
            "fsync",
            lambda *a: (_ for _ in ()).throw(OSError("synthetic storage failure")),
        )
        with pytest.raises(OSError, match="storage"):
            persist_result(output / "B0-result.json", result)
    assert before == {p.name: digest(p) for p in files}
    assert (
        failure_report(output / "B0-journal", RuntimeError("SYNTHETIC"))["samples"]["raw_shots"]
        == 4
    )
    with pytest.raises(FileNotFoundError):
        admit_predecessor(root, output, result["options"], result["fixture_sha256"])
    with pytest.raises(FileExistsError):
        persist_result(output / "B0-result.json", result)


def test_all_raw_observations_bind_reconciliation_result(tmp_path):
    root, output, result = admission_fixture(tmp_path)
    changed = copy.deepcopy(result["evidence"])
    changed["unresolved_evaluation_ids"] = [1]
    changed["evidence_completeness"] = "partial"
    rebuilt = assemble_report(result, changed)
    assert rebuilt["execution_status"] == "evidence_incomplete"
    assert rebuilt["samples"]["best_feasible"]["original_objective"] == 1
    assert not approved_predecessor(rebuilt)
    # The real candidate manifest is checked without importing the smoke script.
    if (ROOT / "SOURCE_MANIFEST.json").exists():
        assert verify_candidate(ROOT)["source_commit"] is None
