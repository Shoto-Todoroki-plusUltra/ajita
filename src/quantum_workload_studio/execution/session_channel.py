"""Private bounded guardian RPC and pre-SDK worker barrier; local trusted operator."""

import hashlib
import importlib.metadata
import json
import os
import platform
import socket
import sys
import time
from pathlib import Path

from quantum_workload_studio.execution.b1_journal import canonical
from quantum_workload_studio.execution.foreground_session import (
    ProcessIdentity,
    identity,
    same_process,
)

PROTOCOL = json.loads(Path(__file__).with_name("session_protocol.json").read_text())


def authoritative_binding(root, fixture, nonce, attempt, *, verification=False):
    from quantum_workload_studio.api.experimental import FROZEN
    from quantum_workload_studio.execution.b1_provenance import verify_candidate
    from quantum_workload_studio.execution.local_b1 import smoke_options

    root = Path(root)
    source = verify_candidate(root)
    data = (root / f"examples/research_mapping/{fixture}.json").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != FROZEN[fixture][1]:
        raise ValueError("frozen fixture mismatch")
    protocol = hashlib.sha256(
        Path(__file__).with_name("session_protocol.json").read_bytes()
    ).hexdigest()
    dist = root / "frontend/dist"
    if not (dist / "index.html").is_file():
        raise ValueError("reviewed frontend build required")
    assets = {}
    for file in sorted(dist.rglob("*")):
        if file.is_symlink():
            raise ValueError("symlink in frontend build")
        if file.is_file():
            assets[str(file.relative_to(dist))] = hashlib.sha256(file.read_bytes()).hexdigest()
    env = {
        "frontend_build": assets,
        "python": sys.executable,
        "version": platform.python_version(),
        "machine": platform.machine(),
        "packages": {
            n: importlib.metadata.version(n)
            for n in [
                "qiskit",
                "qiskit-aer",
                "numpy",
                "scipy",
                "psutil",
                "pydantic",
                "ortools",
                "fastapi",
            ]
        },
        "locks": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / "requirements").glob("*.lock"))
        },
    }
    return {
        "candidate_id": source["candidate_id"],
        "fixture": fixture,
        "fixture_sha256": digest,
        "options": smoke_options().model_dump(),
        "protocol_sha256": protocol,
        "environment": env,
        "session_nonce": nonce,
        "attempt_id": attempt,
        "purpose": PROTOCOL["test_purpose" if verification else "purpose"],
    }


def exchange(config, command, **payload):
    guardian = ProcessIdentity(**config["guardian"])
    if not same_process(guardian) or time.time() >= config["expires_at"]:
        raise ValueError("guardian expired or absent")
    if guardian.pgid == os.getpgrp() or guardian.sid == os.getsid(0):
        raise ValueError("guardian must be independent")
    request = {
        "command": command,
        "nonce": config["nonce"],
        "attempt_id": config["attempt_id"],
        **payload,
    }
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(PROTOCOL["worker_ack_timeout_s"])
        client.connect(config["socket"])
        client.sendall(canonical(request) + b"\n")
        data = b""
        while not data.endswith(b"\n") and len(data) <= 65536:
            part = client.recv(65536)
            if not part:
                break
            data += part
    response = json.loads(data)
    if (
        response.get("ok") is not True
        or response.get("nonce") != config["nonce"]
        or response.get("attempt_id") != config["attempt_id"]
    ):
        raise ValueError("guardian denied or mismatched acknowledgment")
    if not same_process(guardian) or time.time() >= min(
        config["expires_at"], response["expires_at"]
    ):
        raise ValueError("stale guardian acknowledgment")
    return response


def worker_barrier(config, *, entry_module="quantum_workload_studio.execution.local_b1"):
    # Called before numerical/SDK imports by both genuine and fixed nonquantum worker.
    member = identity(os.getpid(), "worker", config["nonce"])
    local_file = Path(__file__).with_name("local_b1.py")
    entry_path = Path(sys.modules[entry_module].__file__).resolve()
    response = exchange(
        config,
        "worker_ready",
        identity=member.document(),
        module_sha256=hashlib.sha256(local_file.read_bytes()).hexdigest(),
        entry_path=str(entry_path),
        entry_sha256=hashlib.sha256(entry_path.read_bytes()).hexdigest(),
        pre_ack_sdk_imports=[
            n for n in ["numpy", "scipy", "qiskit", "qiskit_aer"] if n in sys.modules
        ],
    )
    if response.get("worker") != member.document():
        raise ValueError("worker acknowledgment identity mismatch")
    return {
        "guardian_verified": True,
        "worker_identity": member.document(),
        "local_b1_sha256": hashlib.sha256(local_file.read_bytes()).hexdigest(),
    }


def atomic_record(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".pending")
    with temporary.open("xb") as f:
        f.write(canonical(value) + b"\n")
        f.flush()
        os.fsync(f.fileno())
    os.link(temporary, path)
    temporary.unlink()
