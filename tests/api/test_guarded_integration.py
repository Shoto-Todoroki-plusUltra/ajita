"""Connected API/engine/admission tests; fake controller and nonquantum supervisor explicit."""

import hashlib
import json
import os
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from quantum_workload_studio.api import experimental, guarded_session
from quantum_workload_studio.api.app import create_app
from quantum_workload_studio.execution import local, local_b1, session_channel
from quantum_workload_studio.execution.b1_journal import Journal
from quantum_workload_studio.execution.one_use_authorization import reserve

API = "/api/experimental/timetable/local/attempt"
CAP = "/api/experimental/timetable/local/capability"
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def test_ui_assets():
    """Backend-only tests own explicit synthetic static assets when no build exists."""
    folder = ROOT / "frontend/dist"
    index = folder / "index.html"
    owned = not folder.exists()
    content = "<!doctype html><title>SYNTHETIC STATIC TEST FIXTURE</title>"
    if owned:
        folder.mkdir()
        index.write_text(content)
    try:
        yield
    finally:
        if owned:
            assert index.read_text() == content
            index.unlink()
            folder.rmdir()


@pytest.fixture
def connected(tmp_path, monkeypatch, test_ui_assets):
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    auth = tmp_path / "authorization"
    auth.mkdir(mode=0o700)
    nonce = "a" * 32
    attempt = str(uuid.uuid4())
    # This fixture injects a NONQUANTUM executor and synthetic permission only.
    # Classical CI has no optional SDK distribution metadata. Mark its absence
    # explicitly in this test-owned binding; runtime/genuine binding is unchanged.
    actual_version = session_channel.importlib.metadata.version

    def synthetic_optional_version(name):
        try:
            return actual_version(name)
        except session_channel.importlib.metadata.PackageNotFoundError:
            if name in {"qiskit", "qiskit-aer", "scipy"}:
                return "ABSENT-IN-SYNTHETIC-TEST"
            raise

    monkeypatch.setattr(session_channel.importlib.metadata, "version", synthetic_optional_version)
    binding = session_channel.authoritative_binding(ROOT, "B0", nonce, attempt, verification=True)
    config = {
        "root": str(ROOT),
        "state": str(state),
        "fixture": "B0",
        "nonce": nonce,
        "attempt_id": attempt,
        "verification": True,
        "guardian": {"source": "SYNTHETIC MOCK CONTROLLER"},
        "binding": binding,
    }
    document = {
        **binding,
        "schema_version": 1,
        "maximum_attempts": 1,
        "expires_at": time.time() + 30,
    }
    path = auth / "authorization.json"
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    calls = []

    def fake_rpc(self, command, **data):
        calls.append(command)
        if command == "capability":
            return {"available": not (auth / "consumed.json").exists()}
        if command == "admit":
            assert data["fixture"] == binding["fixture"]
            return {"reservation": reserve(auth, binding, session_verified=True)}
        if command == "dispatch_started":
            return {}
        if command == "finalized":
            return {}
        raise AssertionError("unsupported mock RPC")

    monkeypatch.setattr(guarded_session.GuardedSession, "rpc", fake_rpc)
    session = guarded_session.NonquantumSession(config)
    # Exercise the actual genuine adapter and run_b1 journal creation with a test-owned
    # supervisor replacing the execution boundary; data remain labelled nonquantum.
    monkeypatch.setattr(
        guarded_session.NonquantumSession, "dispatch", guarded_session.GuardedSession.dispatch
    )
    mode = {"value": "complete"}
    seen = []

    def synthetic_supervise(payload, options, *, cancel, target, on_event):
        assert target is local_b1.b1_worker
        assert payload["session_barrier"] is config
        seen.append(payload)
        worker = Journal(payload["journal_path"], "worker")
        receipt = {
            "evaluation": 0,
            "raw_counts": {"1001": 16, "0000": 48},
            "logical_to_classical": [0, 1, 2, 3],
            "seed": 900001,
            "source": "SYNTHETIC ADAPTER TEST",
        }
        try:
            if mode["value"] == "no_feasible":
                receipt["raw_counts"] = {"0000": 64}
            worker.append("invocation_intent", evaluation=0)
            worker.append("result_returned", evaluation=0)
            worker.append("raw_result", **receipt)
            events = []
            if mode["value"] != "worker_only":
                delivered = dict(receipt)
                if mode["value"] == "contradictory":
                    delivered["raw_counts"] = {"1001": 32, "0000": 32}
                events = [
                    {"kind": "circuit", "logical_to_classical": [0, 1, 2, 3]},
                    {"kind": "samples", **delivered},
                    {
                        "kind": "evaluation_loss",
                        "evaluation": 0,
                        "normalized_loss": 0,
                        "penalized_mean_unscaled": 0,
                    },
                    {
                        "kind": "completed",
                        "optimizer": {
                            "success": False,
                            "status": 3,
                            "nfev": 1,
                            "message": "SYNTHETIC",
                        },
                    },
                ]
                for event in events:
                    on_event(event)
            if mode["value"] == "cancel":
                cancel.set()
            return {
                "execution_status": "timeout" if mode["value"] == "worker_only" else "completed",
                "events": events,
                "worker_exitcode": 0,
                "worker_alive_after_cleanup": False,
                "forced_cleanup": False,
                "cleanup_elapsed_s": 0.0,
                "compute_elapsed_s": 0.01,
                "observed_peak_worker_rss_bytes": None,
            }
        finally:
            worker.close()

    monkeypatch.setattr(local, "supervise", synthetic_supervise)
    app = create_app(enable_quantum=False, experimental_enabled=True, experimental_session=session)
    return app, session, auth, state, calls, seen, mode


def test_connected_api_reserves_calls_native_engine_once_and_projects(connected):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, state, calls, seen, mode = connected
    with TestClient(
        fixed_app(session, ROOT),
        base_url="http://127.0.0.1:8765",
        headers={"Origin": "http://127.0.0.1:8765"},
    ) as client:
        cap = client.get(CAP).json()
        assert (
            cap["state"] == "restricted_guarded_test_mode"
            and cap["genuine_execution_available"] is False
        )
        response = client.post(API, json={"fixture": "B0"})
        assert response.status_code == 200
        result = response.json()
        assert (
            result["execution_mode"] == "guarded_nonquantum_test"
            and not result["genuine_execution"]
        )
        assert (
            result["received_shots"] == result["delivered_shots"] == result["decoded_shots"] == 64
        )
        assert result["feasible_shots"] == 16 and result["invalid_shots"] == 48
        assert result["best_original_objective_across_trace"] == result["exact_reference"] == 1
        assert result["absolute_gap"] == 0 and result["optimizer"]["reported_success"] is False
        assert result["seal_status"] == "sealed" and result["final_parameter_result"] is None
        assert client.post(API, json={"fixture": "B0"}).status_code == 503
    assert (auth / "consumed.json").exists()
    assert calls.count("admit") == 1
    assert len(seen) == 1
    journals = list((state / "attempts").glob("*/journal/attempt.json"))
    assert len(journals) == 1
    assert (
        "authorization" not in json.dumps(result)
        and str(state) not in json.dumps(result)
        and session.config["nonce"] not in json.dumps(result)
    )


@pytest.mark.parametrize("mode_value", ["worker_only", "contradictory", "cancel"])
def test_partial_and_contradictory_native_path(connected, mode_value):
    app, session, auth, state, calls, seen, mode = connected
    mode["value"] = mode_value
    with TestClient(app) as client:
        response = client.post(API, json={"fixture": "B0"})
        assert response.status_code == 200
        result = response.json()
        assert result["received_shots"] == 64
        if mode_value in {"worker_only", "contradictory"}:
            assert result["assignment"] is None and result["decoded_shots"] == 0
            assert (
                result["unvalidated_shots"] == 64 and result["evidence_completeness"] != "complete"
            )
        if mode_value == "cancel":
            assert result["execution_status"] == "cancelled"
        assert result["execution_mode"] == "guarded_nonquantum_test"
    assert (auth / "consumed.json").exists()


def test_reserved_session_rejects_other_compute_and_wrong_fixture(connected):
    app, _, auth, _, _, seen, _ = connected
    with TestClient(app) as client:
        for path in ["/api/problems/tsp/solve", "/api/problems/timetable/solve"]:
            response = client.post(path, json={})
            assert (
                response.status_code == 503
                and response.json()["error"]["code"] == "reserved_session"
            )
        assert client.post(API, json={"fixture": "B1"}).status_code == 422
    assert not seen and not (auth / "consumed.json").exists()


@pytest.mark.parametrize(
    "field",
    ["candidate_id", "fixture_sha256", "options", "environment", "purpose", "protocol_sha256"],
)
def test_source_environment_purpose_mismatch_denied(connected, field):
    app, _, auth, _, _, seen, _ = connected
    p = auth / "authorization.json"
    doc = json.loads(p.read_text())
    doc[field] = "INVALID"
    p.write_text(json.dumps(doc))
    with TestClient(app) as client:
        assert client.post(API, json={"fixture": "B0"}).status_code == 503
    assert not seen and not (auth / "consumed.json").exists()


def test_expired_auth_denied_at_api(connected):
    app, _, auth, _, _, seen, _ = connected
    p = auth / "authorization.json"
    doc = json.loads(p.read_text())
    doc["expires_at"] = 0
    p.write_text(json.dumps(doc))
    with TestClient(app) as client:
        assert client.post(API, json={"fixture": "B0"}).status_code == 503
    assert not seen


@pytest.mark.parametrize("failed_name", ["result.json", "seal.json"])
def test_finalization_never_false_seals(connected, monkeypatch, failed_name):
    app, _, auth, _, _, _, _ = connected
    original = experimental.persist_result

    def fail(path, value):
        if Path(path).name == failed_name:
            raise OSError("SYNTHETIC storage failure")
        return original(path, value)

    monkeypatch.setattr(experimental, "persist_result", fail)
    with TestClient(app) as client:
        result = client.post(API, json={"fixture": "B0"}).json()
        assert result["seal_status"] == "failed" and result["issue"] == "finalization_failed"
    assert (auth / "consumed.json").exists()


def test_worker_missing_ack_fails_before_sdk(monkeypatch):
    calls = []

    def deny(*args, **kwargs):
        calls.append(kwargs)
        raise ValueError("synthetic denied acknowledgment")

    monkeypatch.setattr(session_channel, "exchange", deny)
    with pytest.raises(ValueError):
        session_channel.worker_barrier({"nonce": "a" * 32})
    assert len(calls) == 1


def test_worker_stale_identity_ack_rejected(monkeypatch):
    monkeypatch.setattr(session_channel, "exchange", lambda *a, **k: {"worker": {"pid": -1}})
    with pytest.raises(ValueError, match="identity mismatch"):
        session_channel.worker_barrier({"nonce": "a" * 32})


def test_pre_sdk_barrier_source_order():
    source = (ROOT / "src/quantum_workload_studio/execution/local_b1.py").read_text()
    worker = source[source.index("def b1_worker(") : source.index("class Trace:")]
    assert (
        worker.index("provenance = worker_barrier")
        < worker.index("import numpy")
        < worker.index("StatevectorSampler")
    )


def test_envelope_separate_probe_policy(monkeypatch):
    from quantum_workload_studio.execution import foreground_session as g

    p = g.ProcessIdentity(123450, 1, 1, 123450, 123450, "parent", "n")
    monkeypatch.setattr(g, "same_process", lambda member: True)
    assert sum(session_channel.PROTOCOL["allocations_s"].values()) == 45
    with pytest.raises(ValueError):
        g.ForegroundSession(p, "n", enabled=True, deadline_s=13)
    session = g.ForegroundSession(p, "n", enabled=True, deadline_s=45, policy="application")
    assert session.expired(session.started + 45) and not session.expired(session.started + 44.9)
    with pytest.raises(ValueError):
        g.ForegroundSession(p, "n", enabled=True, deadline_s=46, policy="application")


def test_response_rejects_genuine_label_on_test_backend(connected):
    app, *_ = connected
    with TestClient(app) as client:
        result = client.post(API, json={"fixture": "B0"}).json()
    result["genuine_execution"] = True
    with pytest.raises(ValueError):
        experimental.ExperimentalResult.model_validate(result)


def test_default_and_flag_only_still_deny():
    for enabled in [False, True]:
        with TestClient(create_app(experimental_enabled=enabled)) as client:
            assert client.get(CAP).json()["genuine_execution_available"] is False
            assert client.post(API, json={"fixture": "B0"}).status_code == 503


def test_session_binding_not_taken_from_document(connected):
    _, session, auth, _, _, _, _ = connected
    original = dict(session.config["binding"])
    doc = json.loads((auth / "authorization.json").read_text())
    doc["candidate_id"] = "bad"
    (auth / "authorization.json").write_text(json.dumps(doc))
    assert session.config["binding"] == original


@pytest.mark.parametrize(
    "fault",
    ["nonce", "attempt", "deadline", "parent", "sdk_before_ack", "worker_before_reservation"],
)
def test_guardian_denies_invalid_lifecycle_before_ack(tmp_path, fault, monkeypatch):
    from quantum_workload_studio.execution.application_guardian import Guardian

    guard = object.__new__(Guardian)
    guard.nonce = "a" * 32
    guard.attempt = "test"
    guard.wall_expiry = time.time() + 30
    guard.ready_at = time.monotonic()
    guard.reserved_at = time.monotonic()
    guard.compute_at = time.monotonic()
    guard.origin = time.monotonic()
    guard.session = SimpleNamespace(expired=lambda: fault == "deadline")
    guard.check_parent = lambda doc: (_ for _ in ()).throw(ValueError("invalid parent"))
    request = {
        "nonce": guard.nonce,
        "attempt_id": guard.attempt,
        "command": "worker_ready",
        "pre_ack_sdk_imports": [],
    }
    if fault == "nonce":
        request["nonce"] = "bad"
    if fault == "attempt":
        request["attempt_id"] = "bad"
    if fault == "parent":
        request.update(command="capability", identity={})
    if fault == "sdk_before_ack":
        request["pre_ack_sdk_imports"] = ["numpy"]
    if fault == "worker_before_reservation":
        guard.reserved_at = None
    with pytest.raises((ValueError, KeyError)):
        guard.handle(request)


def test_missing_or_expired_guardian_channel_never_connects(monkeypatch):
    from quantum_workload_studio.execution.foreground_session import identity

    member = identity(os.getpid(), "guardian", "n")
    config = {
        "guardian": member.document(),
        "expires_at": 0,
        "nonce": "n",
        "attempt_id": "t",
        "socket": "/nonexistent",
    }
    with pytest.raises(ValueError):
        session_channel.exchange(config, "capability")


def test_shared_admission_does_not_consume_twice(connected):
    app, _, auth, _, _, seen, _ = connected
    # Bound executor tested with existing concurrency cases; already occupied app
    # must reject before reservation callback, not merely rely on O_EXCL.
    app.state.busy = True
    with TestClient(app) as client:
        assert client.post(API, json={"fixture": "B0"}).status_code == 503
    assert not (auth / "consumed.json").exists() and not seen


def test_actual_guardian_capability_inspection_and_admission(connected):
    from quantum_workload_studio.execution.application_guardian import Guardian

    app, session, auth, state, _, _, _ = connected
    guard = object.__new__(Guardian)
    guard.nonce = session.config["nonce"]
    guard.attempt = session.config["attempt_id"]
    guard.root = ROOT
    guard.fixture = "B0"
    guard.verification = True
    guard.expected = session.config["binding"]
    guard.authorization = auth
    guard.state = state
    guard.wall_expiry = time.time() + 30
    guard.ready_at = time.monotonic()
    guard.reserved_at = None
    guard.session = SimpleNamespace(expired=lambda: False)
    guard.check_parent = lambda document: None  # explicit pure identity substitute
    guard.event = lambda *args, **kwargs: None
    request = {
        "nonce": guard.nonce,
        "attempt_id": guard.attempt,
        "identity": {},
        "command": "capability",
    }
    assert guard.handle(request)["available"] is True
    assert not (auth / "consumed.json").exists()
    path = auth / "authorization.json"
    doc = json.loads(path.read_text())
    doc["purpose"] = "wrong"
    path.write_text(json.dumps(doc))
    assert guard.handle(request)["available"] is False
    doc["purpose"] = guard.expected["purpose"]
    path.write_text(json.dumps(doc))
    request.update(command="admit", fixture="B0")
    assert guard.handle(request)["reservation"]["attempt_id"] == guard.attempt
    assert (auth / "consumed.json").exists()
    with pytest.raises(ValueError):
        guard.handle(request)
    request["command"] = "capability"
    assert guard.handle(request)["available"] is False


def test_consumed_authorization_cannot_advertise_availability(connected):
    from quantum_workload_studio.execution.one_use_authorization import inspect_authorization

    _, session, auth, _, _, _, _ = connected
    expected = session.config["binding"]
    inspect_authorization(auth, expected, session_verified=True)
    reserve(auth, expected, session_verified=True)
    with pytest.raises(FileExistsError):
        inspect_authorization(auth, expected, session_verified=True)


def test_failed_readiness_journal_projection_is_not_a_contradiction(tmp_path):
    """Synthetic pre-SDK readiness failure, not a historical execution replay."""
    instance, research = experimental.fixture_input("B0")
    journal = Journal.create(
        tmp_path / "journal",
        {
            "evidence_mode": "execution",
            "evidence_origin": "SYNTHETIC READINESS DENIAL",
            "instance_sha256": instance.instance_hash(),
            "artifact_sha256": research.artifact_sha256,
            "options": local_b1.smoke_options().model_dump(),
        },
    )
    journal.append("requested")
    with_worker = Journal(journal.path, "worker")
    with_worker.append("worker_observed", source="SYNTHETIC UNIT TEST")
    with_worker.append("error", type="ValueError", message="synthetic guardian readiness denied")
    with_worker.close()
    journal.append("error", type="ValueError", message="synthetic guardian readiness denied")
    journal.append("interrupted", execution_status="error")
    journal.close()
    result = experimental.project(
        "B0",
        "SYNTHETIC-READINESS",
        instance,
        research,
        journal.path,
        {"execution_status": "error"},
        0.0,
    )
    assert result.execution_status == "error" and result.issue == "execution_failed"
    assert result.assignment is None and result.received_shots == 0


def test_completed_no_feasible_candidate_is_not_worker_failure(connected):
    app, _, _, _, _, _, mode = connected
    mode["value"] = "no_feasible"
    with TestClient(app) as client:
        result = client.post(API, json={"fixture": "B0"}).json()
    assert result["execution_status"] == "completed" and result["assignment"] is None
    assert result["feasible_shots"] == 0 and result["invalid_shots"] == 64


def test_guardian_positive_ack_contract_without_process_launch():
    from quantum_workload_studio.execution.application_guardian import Guardian
    from quantum_workload_studio.execution.foreground_session import ProcessIdentity

    guard = object.__new__(Guardian)
    guard.nonce = "b" * 32
    guard.attempt = "SYNTHETIC-ACK"
    guard.root = ROOT
    guard.verification = True
    guard.wall_expiry = time.time() + 30
    guard.reserved_at = time.monotonic()
    guard.compute_at = time.monotonic()
    guard.session = SimpleNamespace(expired=lambda: False, members=[])
    guard.deny_worker = False
    worker = ProcessIdentity(123451, 100.0, 123450, 123450, 123450, "worker", guard.nonce)

    def fake_discovery(member):
        guard.session.members = [member]

    guard.discover = fake_discovery
    guard.event = lambda *args, **kwargs: None
    engine = ROOT / "src/quantum_workload_studio/execution/local_b1.py"
    entry = ROOT / "src/quantum_workload_studio/execution/verification_worker.py"
    response = guard.handle(
        {
            "command": "worker_ready",
            "nonce": guard.nonce,
            "attempt_id": guard.attempt,
            "identity": worker.document(),
            "pre_ack_sdk_imports": [],
            "module_sha256": hashlib.sha256(engine.read_bytes()).hexdigest(),
            "entry_path": str(entry.resolve()),
            "entry_sha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
        }
    )
    assert (
        response["ok"] is True
        and response["worker"] == worker.document()
        and response["expires_at"] > time.time()
    )


def test_worker_accepts_only_its_consistent_identity_ack(monkeypatch):
    from quantum_workload_studio.execution.foreground_session import identity

    member = identity(os.getpid(), "worker", "n")
    monkeypatch.setattr(session_channel, "exchange", lambda *a, **k: {"worker": member.document()})
    result = session_channel.worker_barrier({"nonce": "n"})
    assert result["guardian_verified"] is True and result["worker_identity"] == member.document()


def test_fixed_entrypoint_serves_same_origin_ui_and_guarded_api(connected):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, _, _, _, _, _ = connected
    with TestClient(fixed_app(session, ROOT)) as client:
        index = client.get("/")
        assert index.status_code == 200 and "text/html" in index.headers["content-type"]
        assert client.get(CAP).json()["state"] == "restricted_guarded_test_mode"
        assert client.post("/api/problems/tsp/solve", json={}).status_code == 503


def test_missing_frontend_build_fails_closed(connected, tmp_path):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, _, _, _, _, _ = connected
    with pytest.raises(RuntimeError):
        fixed_app(session, tmp_path)


def test_guardian_finalization_checks_actual_bytes_and_seal(tmp_path):
    from quantum_workload_studio.execution.application_guardian import Guardian

    guard = object.__new__(Guardian)
    guard.nonce = "c" * 32
    guard.attempt = str(uuid.uuid4())
    guard.wall_expiry = time.time() + 30
    guard.reserved_at = time.monotonic()
    guard.session = SimpleNamespace(expired=lambda: False)
    guard.state = tmp_path
    guard.check_parent = lambda doc: None
    guard.event = lambda *args, **kwargs: None
    folder = tmp_path / "attempts" / guard.attempt
    folder.mkdir(parents=True)
    result = folder / "result.json"
    result.write_text('{"synthetic":true}')
    digest = hashlib.sha256(result.read_bytes()).hexdigest()
    seal = folder / "seal.json"
    seal.write_text(json.dumps({"attempt_id": guard.attempt, "result_sha256": digest}))
    request = {
        "command": "finalized",
        "nonce": guard.nonce,
        "attempt_id": guard.attempt,
        "identity": {},
        "result_persisted": True,
        "seal": True,
        "result_sha256": "bad",
    }
    with pytest.raises(ValueError):
        guard.handle(request)
    request["result_sha256"] = digest
    assert guard.handle(request)["ok"] is True
    seal.write_text(json.dumps({"attempt_id": guard.attempt, "result_sha256": "bad"}))
    with pytest.raises(ValueError):
        guard.handle(request)


@pytest.mark.parametrize("unknown", [False, True])
def test_post_ack_topology_monitor_is_fail_closed_without_signalling(monkeypatch, unknown):
    from quantum_workload_studio.execution import application_guardian as module
    from quantum_workload_studio.execution.foreground_session import ProcessIdentity

    guard = object.__new__(module.Guardian)
    guard.acknowledged = True
    guard.registry_safe = True
    parent = ProcessIdentity(123450, 1, 1, 123450, 123450, "parent", "n")
    worker = ProcessIdentity(123451, 2, 123450, 123450, 123450, "worker", "n")
    guard.parent = SimpleNamespace(pid=parent.pid)
    guard.session = SimpleNamespace(members=[parent, worker])
    child = SimpleNamespace(pid=123499 if unknown else worker.pid, create_time=lambda: worker.born)
    monkeypatch.setattr(
        module.psutil, "Process", lambda pid: SimpleNamespace(children=lambda recursive: [child])
    )
    signalled = []
    monkeypatch.setattr(module.os, "kill", lambda *args: signalled.append(args))
    if unknown:
        with pytest.raises(ValueError):
            guard.monitor_topology()
        assert guard.registry_safe is False
    else:
        guard.monitor_topology()
    assert signalled == []


def test_fixed_origin_connected_browser_post(connected):
    """Actual fixed-app middleware, Origin-bearing POST, explicit fake supervisor only."""
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, state, calls, seen, _ = connected
    with TestClient(fixed_app(session, ROOT), base_url="http://127.0.0.1:8765") as client:
        response = client.post(
            API, json={"fixture": "B0"}, headers={"Origin": "http://127.0.0.1:8765"}
        )
    evidence = {
        "status": response.status_code,
        "body": response.json(),
        "reservation_consumed": (auth / "consumed.json").exists(),
        "dispatch_count": len(seen),
        "admit_calls": calls.count("admit"),
    }
    if os.environ.get("V1_REGRESSION_EVIDENCE"):
        Path(os.environ["V1_REGRESSION_EVIDENCE"]).write_text(json.dumps(evidence, indent=2) + "\n")
    assert response.status_code == 200
    result = response.json()
    assert result["execution_mode"] == "guarded_nonquantum_test"
    assert result["received_shots"] == result["delivered_shots"] == result["decoded_shots"] == 64
    assert (
        result["feasible_shots"] == 16
        and result["invalid_shots"] == 48
        and result["unvalidated_shots"] == 0
    )
    assert result["best_original_objective_across_trace"] == result["exact_reference"] == 1
    assert result["absolute_gap"] == 0 and result["assignment"] is not None
    assert result["seal_status"] == "sealed" and result["result_persistence"] == "persisted"
    assert (
        result["execution_status"] == "completed" and result["evidence_completeness"] == "complete"
    )
    assert result["final_parameter_result"] is None
    assert (
        evidence["reservation_consumed"]
        and evidence["admit_calls"] == evidence["dispatch_count"] == 1
    )


@pytest.mark.parametrize(
    "origin",
    [
        "https://127.0.0.1:8765",
        "http://localhost:8765",
        "http://127.0.0.1:8766",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "null",
        "https://evil.example",
        "http://127.0.0.1:8765.evil.example",
        "http://127.0.0.1:8765/",
    ],
)
def test_fixed_origin_rejections_never_reserve(connected, origin):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, _, calls, seen, _ = connected
    with TestClient(fixed_app(session, ROOT), base_url="http://127.0.0.1:8765") as client:
        response = client.post(API, json={"fixture": "B0"}, headers={"Origin": origin})
    assert response.status_code == 403 and response.json()["error"]["code"] == "origin_rejected"
    assert not seen and "admit" not in calls and not (auth / "consumed.json").exists()


def test_origin_policy_instance_isolation_and_ordinary_compatibility(connected):
    from quantum_workload_studio.api.app import ORIGINS
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, *_ = connected
    original = set(ORIGINS)
    before = create_app(enable_quantum=False)
    guarded = fixed_app(session, ROOT)
    after = create_app(enable_quantum=False)
    for app in [before, after]:
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:
            for origin in ["http://127.0.0.1:5173", "http://localhost:5173", None]:
                response = client.post(
                    API, json={"fixture": "B0"}, headers={"Origin": origin} if origin else {}
                )
                assert response.status_code == 503  # route reached; flag/origin does not authorize
            denied = client.post(
                API, json={"fixture": "B0"}, headers={"Origin": "http://127.0.0.1:8765"}
            )
            assert denied.status_code == 403 and denied.json()["error"]["code"] == "origin_rejected"
    assert ORIGINS == original == {"http://127.0.0.1:5173", "http://localhost:5173"}
    with TestClient(guarded, base_url="http://127.0.0.1:8765") as client:
        assert (
            client.post(
                API, json={"fixture": "B0"}, headers={"Origin": "http://127.0.0.1:5173"}
            ).status_code
            == 403
        )


@pytest.mark.parametrize("fault", ["missing", "expired", "consumed", "fixture"])
def test_fixed_allowed_origin_not_sufficient_for_admission(connected, fault):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, _, _, seen, _ = connected
    if fault == "missing":
        (auth / "authorization.json").unlink()
    elif fault == "expired":
        doc = json.loads((auth / "authorization.json").read_text())
        doc["expires_at"] = 0
        (auth / "authorization.json").write_text(json.dumps(doc))
    elif fault == "consumed":
        reserve(auth, session.config["binding"], session_verified=True)
    with TestClient(
        fixed_app(session, ROOT),
        base_url="http://127.0.0.1:8765",
        headers={"Origin": "http://127.0.0.1:8765"},
    ) as client:
        response = client.post(API, json={"fixture": "B1" if fault == "fixture" else "B0"})
    assert response.status_code == (422 if fault == "fixture" else 503)
    assert not seen
    if fault != "consumed":
        assert not (auth / "consumed.json").exists()


@pytest.mark.parametrize(
    "fault", ["content_type", "json", "duplicate", "body_limit", "host", "extra"]
)
def test_fixed_origin_preserves_input_protections(connected, fault):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, _, calls, seen, _ = connected
    body = '{"fixture":"B0"}'
    headers = {"Origin": "http://127.0.0.1:8765", "Content-Type": "application/json"}
    status = 422
    if fault == "content_type":
        headers["Content-Type"] = "text/plain"
        status = 415
    elif fault == "json":
        body = "{"
    elif fault == "duplicate":
        body = '{"fixture":"B0","fixture":"B1"}'
    elif fault == "body_limit":
        body = " " * (2 * 1024**2 + 1)
        status = 413
    elif fault == "host":
        headers["Host"] = "evil.example"
        status = 400
    elif fault == "extra":
        body = '{"fixture":"B0","path":"/private/not-accepted"}'
    with TestClient(fixed_app(session, ROOT), base_url="http://127.0.0.1:8765") as client:
        response = client.post(API, content=body, headers=headers)
    assert response.status_code == status
    assert not seen and "admit" not in calls and not (auth / "consumed.json").exists()


def test_fixed_origin_missing_origin_compatibility_and_competing_routes(connected):
    from quantum_workload_studio.api.guarded_application import fixed_app

    _, session, auth, _, _, seen, _ = connected
    with TestClient(fixed_app(session, ROOT), base_url="http://127.0.0.1:8765") as client:
        for path in ["/api/problems/tsp/solve", "/api/problems/timetable/solve"]:
            response = client.post(path, json={}, headers={"Origin": "http://127.0.0.1:8765"})
            assert (
                response.status_code == 503
                and response.json()["error"]["code"] == "reserved_session"
            )
        assert not seen and not (auth / "consumed.json").exists()
        result = client.post(API, json={"fixture": "B0"})
        assert result.status_code == 200 and result.json()["received_shots"] == 64
    assert len(seen) == 1
