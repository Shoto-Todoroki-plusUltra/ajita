"""Bounded readiness helper for synthetic unit tests; never signals processes."""

import json
import time


def await_json(path, deadline, process):
    while time.monotonic() < deadline:
        if path.exists():
            return json.loads(path.read_text())
        if process.poll() is not None:
            raise RuntimeError("parent exited before readiness")
        time.sleep(0.01)
    raise TimeoutError("missing readiness")
