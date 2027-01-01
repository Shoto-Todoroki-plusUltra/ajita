"""Classical-only browser test server. Never used by ordinary application startup."""

import atexit
import importlib.abc
import importlib.machinery
import json
import os
import sys
from pathlib import Path

ATTEMPTS = []


def denied(*args, **kwargs):
    ATTEMPTS.append("forbidden quantum import or dispatch")
    record()
    raise AssertionError("Protected browser tests prohibit quantum execution")


class Loader(importlib.abc.Loader):
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        denied()


class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"qiskit", "qiskit_aer"}:
            return importlib.machinery.ModuleSpec(fullname, Loader())
        return None


def record():
    folder = os.environ.get("QWS_EVIDENCE_DIR")
    if folder:
        Path(folder, "browser-denials.json").write_text(
            json.dumps({"active": True, "forbidden_attempts": ATTEMPTS}) + "\n"
        )


sys.meta_path.insert(0, Guard())
atexit.register(record)
record()
from quantum_workload_studio.execution import local, local_b1  # noqa: E402

local._qaoa_worker = denied
local_b1.b1_worker = denied
local_b1.run_b1 = denied
from quantum_workload_studio.api.app import create_app  # noqa: E402

app = create_app(enable_quantum=False)
