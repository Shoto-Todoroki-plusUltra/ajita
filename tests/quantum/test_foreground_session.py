"""Pure injected identity/clock/signal tests; NO process launches or terminations."""

import importlib.util
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from quantum_workload_studio.execution import foreground_session as g


@pytest.fixture
def registry(monkeypatch):
    parent = g.ProcessIdentity(123450, 100.0, 1, 123450, 123450, "parent", "nonce")
    worker = g.ProcessIdentity(123451, 101.0, parent.pid, parent.pid, parent.pid, "worker", "nonce")
    table = {p.pid: p for p in (parent, worker)}
    monkeypatch.setattr(
        g, "identity", lambda pid, role, nonce: replace(table[pid], role=role, nonce=nonce)
    )
    monkeypatch.setattr(g, "live", lambda member: True)
    fake = Mock()
    fake.cmdline.return_value = [
        "python",
        "-c",
        "from multiprocessing.resource_tracker import main;main(3)",
    ]
    monkeypatch.setattr(g.psutil, "Process", lambda pid: fake)
    signalled = []
    monkeypatch.setattr(g.os, "kill", lambda pid, sig: signalled.append((pid, sig)))
    return parent, worker, table, signalled, fake


def test_disabled_by_default(registry):
    parent, *_ = registry
    with pytest.raises(ValueError):
        g.ForegroundSession(parent, "nonce")


@pytest.mark.parametrize(
    "field,value", [("nonce", "wrong"), ("role", "worker"), ("pgid", 7), ("sid", 7), ("born", 90.0)]
)
def test_invalid_parent(registry, field, value):
    parent, *_ = registry
    with pytest.raises(ValueError):
        g.ForegroundSession(replace(parent, **{field: value}), "nonce", enabled=True)


@pytest.mark.parametrize(
    "field,value",
    [("nonce", "wrong"), ("role", "other"), ("ppid", 7), ("pgid", 7), ("sid", 7), ("born", 90.0)],
)
def test_invalid_worker_no_signal(registry, field, value):
    parent, worker, _, signals, _ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    with pytest.raises(ValueError):
        session.register(replace(worker, **{field: value}))
    assert signals == []
    assert len(session.members) == 1


def test_correct_identity_and_duplicate(registry):
    parent, worker, *_ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    session.register(worker)
    with pytest.raises(ValueError):
        session.register(worker)


def test_reparented_child_rejected(registry):
    parent, worker, table, signals, _ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    table[worker.pid] = replace(worker, ppid=1)
    with pytest.raises(ValueError):
        session.register(worker)
    assert not signals


def test_unapproved_helper_no_signal(registry):
    parent, worker, _, signals, fake = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    fake.cmdline.return_value = ["unapproved"]
    with pytest.raises(ValueError):
        session.register(replace(worker, role="resource_tracker"))
    assert not signals


def test_approved_helper(registry):
    parent, worker, *_ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    session.register(replace(worker, role="resource_tracker"))
    assert len(session.members) == 2


def test_pid_reuse_never_signalled(registry):
    parent, worker, table, signals, _ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    session.register(worker)
    table[worker.pid] = replace(worker, born=999.0)
    assert not session.terminate(worker, reason="unit")
    assert not signals


def test_unregistered_never_signalled(registry):
    parent, worker, _, signals, _ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    with pytest.raises(ValueError):
        session.terminate(worker, reason="unit")
    assert not signals


def test_signal_rechecks_identity(registry):
    parent, worker, _, signals, _ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True)
    session.register(worker)
    session.terminate(worker, reason="unit injected signal only")
    assert signals == [(worker.pid, g.signal.SIGKILL)]


def test_deadline_exact_boundary(registry):
    parent, *_ = registry
    session = g.ForegroundSession(parent, "nonce", enabled=True, deadline_s=2)
    assert not session.expired(session.started + 1.99)
    assert session.expired(session.started + 2)


@pytest.mark.parametrize("deadline", [0, -1, 13])
def test_invalid_deadline(registry, deadline):
    parent, *_ = registry
    with pytest.raises(ValueError):
        g.ForegroundSession(parent, "nonce", enabled=True, deadline_s=deadline)


def test_guardian_cannot_be_target(registry):
    parent, *_ = registry
    pid = g.os.getpid()
    with pytest.raises(ValueError):
        g.ForegroundSession(replace(parent, pid=pid, pgid=pid, sid=pid), "nonce", enabled=True)


def test_missing_readiness_no_process_action(tmp_path, monkeypatch):
    # Importing the technical unit-test helper has no process side effects.
    path = Path(__file__).resolve().parents[1] / "helpers/readiness.py"
    spec = importlib.util.spec_from_file_location("owned_harness_unit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    process = Mock()
    process.poll.return_value = None
    monkeypatch.setattr(module.time, "monotonic", Mock(side_effect=[0, 2]))
    monkeypatch.setattr(module.time, "sleep", lambda duration: None)
    with pytest.raises(TimeoutError, match="missing readiness"):
        module.await_json(tmp_path / "missing", 1, process)
    process.terminate.assert_not_called()
    process.kill.assert_not_called()
