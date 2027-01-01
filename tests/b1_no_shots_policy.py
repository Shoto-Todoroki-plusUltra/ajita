"""Additional opt-in denial for B1 while running pre-shot regression tests."""

import json
from pathlib import Path

import pytest

ATTEMPTS = []


def pytest_addoption(parser):
    parser.addoption("--b1-policy-evidence", default=None)


def pytest_sessionfinish(session, exitstatus):
    path = session.config.getoption("--b1-policy-evidence")
    if path:
        Path(path).write_text(
            json.dumps(
                {
                    "forbidden_call_attempts": ATTEMPTS,
                    "pytest_exitstatus": int(exitstatus),
                    "policy": "no actual B1 worker",
                },
                indent=2,
            )
            + "\n"
        )
    if ATTEMPTS:
        session.exitstatus = 1


@pytest.fixture(autouse=True)
def forbid_b1_worker_execution(monkeypatch):
    from quantum_workload_studio.execution import local_b1

    def denied(*args, **kwargs):
        ATTEMPTS.append("forbidden B1 worker invocation")
        raise AssertionError("Pre-shot regressions forbid real B1 worker execution")

    monkeypatch.setattr(local_b1, "b1_worker", denied)
