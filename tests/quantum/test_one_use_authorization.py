"""Synthetic temporary authorization primitives; never genuine dispatch."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from quantum_workload_studio.execution.one_use_authorization import BINDINGS, reserve


@pytest.fixture
def auth(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    expected = {key: "SYNTHETIC_TEST_ONLY" for key in BINDINGS}
    expected.update(fixture="B0", options={"shots": 64}, environment={"python": "synthetic"})
    document = {**expected, "schema_version": 1, "maximum_attempts": 1, "expires_at": 120.0}
    path = root / "authorization.json"
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    return root, expected, document


def write(root, document):
    (root / "authorization.json").write_text(json.dumps(document))


def test_missing_session_fails_closed(auth):
    root, expected, _ = auth
    with pytest.raises(ValueError):
        reserve(root, expected, now=100)
    assert not (root / "consumed.json").exists()


def test_one_use_and_failure_consumption(auth):
    root, expected, _ = auth
    result = reserve(root, expected, session_verified=True, now=100)
    assert result["attempt_id"] == "SYNTHETIC_TEST_ONLY"
    with pytest.raises(FileExistsError):
        reserve(root, expected, session_verified=True, now=100)


@pytest.mark.parametrize("key", sorted(BINDINGS))
def test_each_binding_mismatch(auth, key):
    root, expected, document = auth
    document[key] = {"wrong": True} if key in {"options", "environment"} else "WRONG"
    write(root, document)
    with pytest.raises(ValueError):
        reserve(root, expected, session_verified=True, now=100)
    assert not (root / "consumed.json").exists()


@pytest.mark.parametrize("expiry", [99, 100, 161, True, float("nan"), float("inf"), None])
def test_expiry(auth, expiry):
    root, expected, document = auth
    document["expires_at"] = expiry
    write(root, document)
    with pytest.raises(ValueError):
        reserve(root, expected, session_verified=True, now=100)


@pytest.mark.parametrize(
    "key,value",
    [("maximum_attempts", 2), ("maximum_attempts", True), ("schema_version", True), ("extra", 1)],
)
def test_schema(auth, key, value):
    root, expected, document = auth
    document[key] = value
    write(root, document)
    with pytest.raises(ValueError):
        reserve(root, expected, session_verified=True, now=100)


def test_concurrent_reservation(auth):
    root, expected, _ = auth

    def attempt(_):
        try:
            reserve(root, expected, session_verified=True, now=100)
            return "reserved"
        except FileExistsError:
            return "denied"

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(attempt, range(8)))
    assert outcomes.count("reserved") == 1 and outcomes.count("denied") == 7


def test_symlink_auth_denied(auth, tmp_path):
    root, expected, _ = auth
    path = root / "authorization.json"
    target = tmp_path / "target"
    path.rename(target)
    path.symlink_to(target)
    with pytest.raises(OSError):
        reserve(root, expected, session_verified=True, now=100)


def test_unsafe_mode_denied(auth):
    root, expected, _ = auth
    (root / "authorization.json").chmod(0o644)
    with pytest.raises(ValueError):
        reserve(root, expected, session_verified=True, now=100)


def test_missing_auth(auth):
    root, expected, _ = auth
    (root / "authorization.json").unlink()
    with pytest.raises(FileNotFoundError):
        reserve(root, expected, session_verified=True, now=100)


def test_no_dispatch_import():
    from quantum_workload_studio.execution import one_use_authorization as module

    assert not hasattr(module, "run_b1")


def test_duplicate_keys(auth):
    root, expected, _ = auth
    path = root / "authorization.json"
    text = path.read_text()
    path.write_text(text[:-1] + ',"maximum_attempts":1}')
    with pytest.raises(ValueError):
        reserve(root, expected, session_verified=True, now=100)


def test_write_failure_still_consumes(auth, monkeypatch):
    root, expected, _ = auth
    with monkeypatch.context() as m:
        m.setattr(os, "write", lambda *args: 0)
        with pytest.raises(OSError):
            reserve(root, expected, session_verified=True, now=100)
    with pytest.raises(FileExistsError):
        reserve(root, expected, session_verified=True, now=100)
