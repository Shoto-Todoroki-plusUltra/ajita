"""Private API synthetic injection only; no real sampler or optimizer worker."""

import asyncio
import hashlib
import json
import threading

import httpx
import pytest
from fastapi.testclient import TestClient

from quantum_workload_studio.api import experimental
from quantum_workload_studio.api.app import create_app
from quantum_workload_studio.api.experimental import ExperimentalResult, SyntheticExecutor
from quantum_workload_studio.execution.b1_journal import Journal
from quantum_workload_studio.execution.research_mapping import decode_b1_readouts

ENDPOINT = "/api/experimental/timetable/local/attempt"
CAPABILITY = "/api/experimental/timetable/local/capability"


def emit(instance, research, parent, cancel, mode="complete"):
    worker = Journal(parent.path, "worker")
    n = len(research.artifact.variables)
    counts = {"1001": 1, "0000": 3} if n == 4 else {"00100001": 1, "00000000": 3}
    if mode == "no_feasible":
        counts = {"0" * n: 4}
    event = {
        "evaluation": 0,
        "source": "SYNTHETIC API TEST",
        "raw_counts": counts,
        "logical_to_classical": list(range(n)),
        "seed": 900001,
    }
    try:
        worker.append("invocation_intent", evaluation=0)
        worker.append("result_returned", evaluation=0)
        worker.append("raw_result", **event)
        if mode != "worker_only":
            parent.append("result_returned", evaluation=0)
            parent.append("raw_result", **event)
            decoded = decode_b1_readouts(instance, research, counts, list(range(n)))
            if mode == "lying_objective":
                for row in decoded["decoded_rows"]:
                    if row["validation"]["feasible"]:
                        row["original_objective"] = -900
            if mode == "worker_validation":
                worker.append("validated", evaluation=0, validation=decoded)
            else:
                parent.append("validated", evaluation=0, validation=decoded)
            parent.append("evaluation_completed", evaluation=0)
        if mode == "later_failure":
            worker.append("invocation_intent", evaluation=1)
            parent.append("interrupted", reason="synthetic")
        elif mode in {"timeout", "cancelled"}:
            parent.append("interrupted", reason=mode)
        elif mode != "worker_only":
            parent.append(
                "optimizer",
                success=False,
                status=3,
                message="/private/internal/path must never escape",
            )
            parent.append("attempt_completed", execution_status="completed")
    finally:
        worker.close()
    return {
        "execution_status": "timeout"
        if mode in {"timeout", "worker_only"}
        else "cancelled"
        if mode == "cancelled"
        else "error"
        if mode == "later_failure"
        else "completed",
        "cleanup": {
            "worker_exitcode": 0,
            "worker_alive_after_cleanup": False,
            "forced_cleanup": False,
        },
    }


def app_for(tmp_path, mode="complete", callback=None, **kwargs):
    if callback is None:

        def callback(i, r, j, c):
            return emit(i, r, j, c, mode)

    return create_app(
        experimental_enabled=True,
        experimental_executor=SyntheticExecutor(callback),
        experimental_storage_root=tmp_path / "attempts",
        experimental_dependency_probe=lambda: True,
        **kwargs,
    )


@pytest.mark.parametrize(
    "enabled,executor,available,state",
    [
        (False, False, True, "disabled"),
        (True, False, True, "genuine_execution_unavailable"),
        (True, True, False, "dependencies_unavailable"),
    ],
)
def test_capability_no_genuine_execution(tmp_path, enabled, executor, available, state):
    callback = SyntheticExecutor(emit) if executor else None
    app = create_app(
        enable_quantum=True,
        experimental_enabled=enabled,
        experimental_executor=callback,
        experimental_storage_root=tmp_path / "root",
        experimental_dependency_probe=lambda: available,
    )
    with TestClient(app) as client:
        assert client.get(CAPABILITY).json()["state"] == state
        assert client.get(CAPABILITY).json()["genuine_execution_available"] is False
        assert client.post(ENDPOINT, json={"fixture": "B0"}).status_code == 503
        assert client.get("/api/health").json()["quantum_enabled"] is True
    assert not (tmp_path / "root").exists()


def test_reject_runner_injection():
    from quantum_workload_studio.execution.local_b1 import run_b1

    with pytest.raises(ValueError, match="genuine"):
        create_app(experimental_enabled=True, experimental_executor=run_b1)
    with pytest.raises(ValueError):
        SyntheticExecutor(run_b1)


@pytest.mark.parametrize(
    "extra",
    [
        {"fixture": "unknown"},
        {"shots": 65},
        {"backend": "aer"},
        {"journal_path": "../../evil"},
        {"code": "eval()"},
        {"max_evaluations": 100},
        {"instance": {}},
        {"qubo": {}},
    ],
)
def test_request_bounds_and_unknown_fields(tmp_path, extra):
    with TestClient(app_for(tmp_path)) as client:
        assert client.post(ENDPOINT, json={"fixture": "B0", **extra}).status_code == 422
    assert not (tmp_path / "attempts").exists()


@pytest.mark.parametrize(
    "mode,received,decoded,feasible,status",
    [
        ("complete", 4, 4, 1, "completed"),
        ("no_feasible", 4, 4, 0, "completed"),
        ("worker_only", 4, 0, 0, "timeout"),
        ("later_failure", 4, 4, 1, "error"),
        ("timeout", 4, 4, 1, "timeout"),
        ("cancelled", 4, 4, 1, "cancelled"),
        ("lying_objective", 4, 0, 0, "evidence_incomplete"),
        ("worker_validation", 4, 0, 0, "evidence_incomplete"),
    ],
)
def test_synthetic_outcomes(tmp_path, mode, received, decoded, feasible, status):
    with TestClient(app_for(tmp_path, mode)) as client:
        response = client.post(ENDPOINT, json={"fixture": "B0"})
    assert response.status_code == 200, response.text
    r = ExperimentalResult.model_validate(response.json())
    assert r.execution_status == status
    assert (r.received_shots, r.decoded_shots, r.feasible_shots) == (received, decoded, feasible)
    assert r.invalid_shots == decoded - feasible
    assert r.unvalidated_shots == received - decoded
    assert r.genuine_execution is False and r.execution_mode == "synthetic_test"
    assert r.result_persistence == "persisted" and r.seal_status == "sealed"
    if feasible:
        assert r.best_original_objective_across_trace == 1 and r.assignment is not None
    else:
        assert r.assignment is None and r.best_original_objective_across_trace is None
    assert r.final_parameter_result is None
    assert (
        "/private" not in response.text
        and "journal" not in response.text
        and "localhost" not in response.text
    )
    path = tmp_path / "attempts" / r.attempt_id
    assert (
        json.loads((path / "seal.json").read_text())["result_sha256"]
        == hashlib.sha256((path / "result.json").read_bytes()).hexdigest()
    )


@pytest.mark.parametrize("fixture", ["B0", "B1"])
def test_fixed_workload_and_exclusive_attempts(tmp_path, fixture):
    with TestClient(app_for(tmp_path)) as c:
        first = c.post(ENDPOINT, json={"fixture": fixture}).json()
        second = c.post(ENDPOINT, json={"fixture": fixture}).json()
    assert first["attempt_id"] != second["attempt_id"]
    assert (tmp_path / "attempts").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("failure", ["result", "seal"])
def test_finalization_failure_without_false_seal(tmp_path, monkeypatch, failure):
    original = experimental.persist_result

    def fail(path, value):
        if path.name == ("result.json" if failure == "result" else "seal.json"):
            raise OSError("/private/secret storage error")
        return original(path, value)

    monkeypatch.setattr(experimental, "persist_result", fail)
    with TestClient(app_for(tmp_path)) as c:
        response = c.post(ENDPOINT, json={"fixture": "B0"})
    r = response.json()
    assert r["issue"] == "finalization_failed" and r["seal_status"] == "failed"
    assert r["received_shots"] == 4 and r["feasible_shots"] == 1
    assert not (tmp_path / "attempts" / r["attempt_id"] / "seal.json").exists()
    assert "secret" not in response.text


def test_adapter_exception_sanitized_and_partial_retained(tmp_path):
    def fail(i, r, j, c):
        emit(i, r, j, c)
        raise RuntimeError("/" + "Users/private secret token")

    with TestClient(app_for(tmp_path, callback=fail)) as c:
        response = c.post(ENDPOINT, json={"fixture": "B0"})
    assert response.status_code == 200
    assert response.json()["execution_status"] == "error"
    assert response.json()["received_shots"] == 4
    assert "secret" not in response.text and ("/" + "Users") not in response.text


def test_storage_symlink_and_reuse(tmp_path, monkeypatch):
    target = tmp_path / "real"
    target.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        experimental.private_root(link)
    root = experimental.private_root(tmp_path / "safe")
    identifier, _ = experimental.allocate(root)
    monkeypatch.setattr(experimental.uuid, "uuid4", lambda: identifier)
    with pytest.raises(FileExistsError):
        experimental.allocate(root)


def test_shared_admission_blocks_classical_and_tsp(tmp_path, instance):
    entered, release = threading.Event(), threading.Event()

    def wait(i, r, j, cancel):
        entered.set()
        assert release.wait(3)
        return emit(i, r, j, cancel)

    app = app_for(tmp_path, callback=wait)

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            first = asyncio.create_task(c.post(ENDPOINT, json={"fixture": "B0"}))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                classical = await c.post(
                    "/api/problems/tsp/solve",
                    json={"instance": instance.model_dump(), "solver": "exact_tsp"},
                )
                timetable = await c.post(
                    "/api/problems/timetable/solve",
                    json={
                        "instance": experimental.fixture_input("B0")[0].model_dump(),
                        "solver": "enumeration",
                    },
                )
                assert classical.status_code == timetable.status_code == 503
                assert (await c.post(ENDPOINT, json={"fixture": "B0"})).status_code == 503
            finally:
                release.set()
            assert (await first).status_code == 200

    asyncio.run(scenario())


def test_schema_contains_new_contract_and_classical_unchanged(tmp_path):
    schema = app_for(tmp_path).openapi()
    assert ENDPOINT in schema["paths"] and CAPABILITY in schema["paths"]
    assert schema["components"]["schemas"]["Solve"]["properties"]["method"]["const"] == "classical"
    with pytest.raises(ValueError):
        ExperimentalResult.model_validate({"attempt_id": "bad"})


@pytest.mark.parametrize("mode", ["disconnect", "cancel"])
def test_disconnect_and_task_cancel_hold_admission_until_cleanup(tmp_path, mode):
    entered, cancelled, release, cleaned = (threading.Event() for _ in range(4))

    def wait(i, r, j, cancel):
        entered.set()
        if not cancel.wait(2):
            raise RuntimeError("test cancellation not propagated")
        cancelled.set()
        assert release.wait(2)
        outcome = emit(i, r, j, cancel, "cancelled")
        cleaned.set()
        return outcome

    app = app_for(tmp_path, callback=wait)

    async def scenario():
        body = json.dumps({"fixture": "B0"}).encode()
        disconnect = asyncio.Event()
        sent = False
        messages = []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": ENDPOINT,
            "raw_path": ENDPOINT.encode(),
            "query_string": b"",
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
            "client": ("127.0.0.1", 1234),
            "server": ("127.0.0.1", 8000),
            "root_path": "",
        }
        task = asyncio.create_task(app(scope, receive, send))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            if mode == "cancel":
                task.cancel()
            else:
                disconnect.set()
            assert await asyncio.to_thread(cancelled.wait, 2)
            assert app.state.busy and not cleaned.is_set()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as c:
                assert (await c.post(ENDPOINT, json={"fixture": "B0"})).status_code == 503
        finally:
            release.set()
        try:
            await asyncio.wait_for(task, 3)
        except asyncio.CancelledError:
            assert mode == "cancel"
        assert cleaned.is_set() and not app.state.busy
        assert len(list((tmp_path / "attempts").iterdir())) == 1

    asyncio.run(scenario())


def test_genuine_tsp_route_shares_busy_gate(tmp_path, instance, monkeypatch):
    # Availability is simulated only to exercise shared admission without an SDK.
    # The busy gate must reject before any quantum execution boundary.
    import importlib.util

    actual_probe = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: object() if name == "qiskit" else actual_probe(name),
    )
    entered, release = threading.Event(), threading.Event()

    def wait(i, r, j, cancel):
        entered.set()
        assert release.wait(3)
        return emit(i, r, j, cancel)

    app = app_for(tmp_path, callback=wait, enable_quantum=True)

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as c:
            first = asyncio.create_task(c.post(ENDPOINT, json={"fixture": "B0"}))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                response = await c.post(
                    "/api/problems/tsp/solve",
                    json={"instance": instance.model_dump(), "method": "quantum_local"},
                )
                assert response.status_code == 503 and response.json()["error"]["code"] == "busy"
            finally:
                release.set()
            await first

    asyncio.run(scenario())


def test_count_model_rejects_impossible_conservation(tmp_path):
    with TestClient(app_for(tmp_path)) as c:
        data = c.post(ENDPOINT, json={"fixture": "B0"}).json()
    data["decoded_shots"] = 999
    with pytest.raises(ValueError, match="conservation"):
        ExperimentalResult.model_validate(data)
