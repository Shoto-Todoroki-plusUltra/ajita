"""Additional denial at real B1 supervision boundary; synthetic overrides stay explicit."""

import json
from pathlib import Path

import pytest

ATTEMPTS = []


def pytest_addoption(parser):
    parser.addoption("--genuine-policy-evidence", default=None)


@pytest.fixture(autouse=True)
def deny_genuine_dispatch(monkeypatch):
    from quantum_workload_studio.execution import local, local_b1

    original = local.supervise

    def guarded(*args, **kwargs):
        if kwargs.get("target") is local_b1.b1_worker:
            ATTEMPTS.append("B1 supervision dispatch denied")
            raise AssertionError("Protected verification forbids genuine B1 dispatch")
        return original(*args, **kwargs)

    monkeypatch.setattr(local, "supervise", guarded)


def pytest_sessionfinish(session, exitstatus):
    path = session.config.getoption("--genuine-policy-evidence")
    if path:
        Path(path).write_text(
            json.dumps(
                {
                    "forbidden_dispatch_attempts": ATTEMPTS,
                    "exitstatus": int(exitstatus),
                    "scope": "real B1 supervision; test-owned synthetic supervisor replacements remain explicit",
                },
                indent=2,
            )
            + "\n"
        )
    if ATTEMPTS:
        session.exitstatus = 1
