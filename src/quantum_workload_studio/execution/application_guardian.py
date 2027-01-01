"""Fixed private foreground app launcher. No arbitrary command/backend dispatch."""

import argparse
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psutil

from quantum_workload_studio.execution.foreground_session import (
    ForegroundSession,
    ProcessIdentity,
    identity,
    live,
    same_process,
)
from quantum_workload_studio.execution.one_use_authorization import (
    inspect_authorization,
    private_directory,
    reserve,
)
from quantum_workload_studio.execution.session_channel import (
    PROTOCOL,
    atomic_record,
    authoritative_binding,
)


class Guardian:
    def __init__(
        self,
        root,
        state,
        authorization,
        fixture,
        nonce,
        attempt,
        *,
        verification=False,
        deny_worker=False,
    ):
        self.root = Path(root).resolve()
        self.state = private_directory(state)
        if any(self.state.iterdir()):
            raise ValueError("exclusive empty session state required")
        self.authorization = private_directory(authorization)
        self.fixture = fixture
        self.nonce = nonce
        self.attempt = str(uuid.UUID(attempt))
        if len(nonce) != 32 or any(x not in "0123456789abcdef" for x in nonce):
            raise ValueError("session nonce must be32 hex characters")
        self.verification = verification
        self.deny_worker = deny_worker
        if deny_worker and not verification:
            raise ValueError("denial probe is verification-only")
        self.expected = authoritative_binding(
            self.root, fixture, nonce, self.attempt, verification=verification
        )
        self.events = []
        self.ready_at = None
        self.reserved_at = None
        self.compute_at = None
        self.finished = False
        self.session = None
        self.parent = None
        self.registry_safe = True
        self.acknowledged = False

    def event(self, kind, **data):
        value = {"kind": kind, "monotonic": time.monotonic(), **data}
        self.events.append(value)
        with (self.state / "guardian.jsonl").open("a") as f:
            f.write(json.dumps(value, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def check_parent(self, doc):
        member = ProcessIdentity(**doc)
        if member != self.session.parent or not same_process(member):
            raise ValueError("application identity mismatch")

    def discover(self, worker):
        self.session.register(worker)
        for child in psutil.Process(self.parent.pid).children(recursive=True):
            if child.pid != worker.pid:
                self.session.register(identity(child.pid, "resource_tracker", self.nonce))
        actual = {p.pid for p in psutil.Process(self.parent.pid).children(recursive=True)}
        registered = {m.pid for m in self.session.members if m.role != "parent"}
        if actual != registered:
            raise ValueError("unapproved process topology")

    def monitor_topology(self):
        """Detect new descendants after ACK; this is monitoring, not kernel containment."""
        if not self.acknowledged:
            return
        known = {m.pid: m for m in self.session.members}
        try:
            children = psutil.Process(self.parent.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            return
        for child in children:
            try:
                expected = known.get(child.pid)
                if expected is None or child.create_time() != expected.born:
                    self.registry_safe = False
                    raise ValueError("unapproved descendant topology after worker acknowledgment")
            except psutil.NoSuchProcess:
                continue

    def handle(self, request):
        if (
            request.get("nonce") != self.nonce
            or request.get("attempt_id") != self.attempt
            or self.session.expired()
        ):
            raise ValueError("session binding or deadline mismatch")
        command = request.get("command")
        now = time.monotonic()
        response = {
            "ok": True,
            "nonce": self.nonce,
            "attempt_id": self.attempt,
            "expires_at": self.wall_expiry,
        }
        if command != "worker_ready":
            self.check_parent(request["identity"])
        if command == "server_ready":
            if self.ready_at is not None or now > self.origin + 5:
                raise ValueError("invalid server readiness")
            self.ready_at = now
            self.event("server_ready", identity=request["identity"])
        elif command == "capability":
            response["available"] = (
                self.ready_at is not None and self.reserved_at is None and now <= self.ready_at + 8
            )
            if response["available"]:
                try:
                    if (
                        authoritative_binding(
                            self.root,
                            self.fixture,
                            self.nonce,
                            self.attempt,
                            verification=self.verification,
                        )
                        != self.expected
                    ):
                        raise ValueError("capability source/environment mismatch")
                    inspect_authorization(self.authorization, self.expected, session_verified=True)
                except (OSError, ValueError, TypeError, KeyError):
                    response["available"] = False
        elif command == "admit":
            if self.ready_at is None or now > self.ready_at + 8 or self.reserved_at is not None:
                raise ValueError("admission unavailable or consumed")
            if request.get("fixture") != self.fixture:
                raise ValueError("unsupported session fixture")
            if (
                authoritative_binding(
                    self.root,
                    self.fixture,
                    self.nonce,
                    self.attempt,
                    verification=self.verification,
                )
                != self.expected
            ):
                raise ValueError("source/environment changed after session creation")
            # Expected values were computed from source/runtime before reading owner record.
            reservation = reserve(self.authorization, self.expected, session_verified=True)
            self.reserved_at = time.monotonic()
            atomic_record(self.state / "reservation.json", reservation)
            self.event("reserved", binding_sha256=reservation["binding_sha256"])
            response["reservation"] = reservation
        elif command == "dispatch_started":
            if (
                self.reserved_at is None
                or self.compute_at is not None
                or self.ready_at is None
                or now > self.ready_at + 8
            ):
                raise ValueError("dispatch outside reserved admission window")
            self.compute_at = now
            self.event("dispatch_started")
        elif command == "worker_ready":
            if self.reserved_at is None or self.compute_at is None or now >= self.compute_at + 20:
                raise ValueError("worker before reservation or expired computation")
            if request.get("pre_ack_sdk_imports") != []:
                raise ValueError("SDK imported before guardian barrier")
            worker = ProcessIdentity(**request["identity"])
            source = self.root / "src/quantum_workload_studio/execution/local_b1.py"
            if request.get("module_sha256") != hashlib.sha256(source.read_bytes()).hexdigest():
                raise ValueError("worker module identity mismatch")
            entry = (
                self.root
                / "src/quantum_workload_studio/execution"
                / ("verification_worker.py" if self.verification else "local_b1.py")
            )
            if (
                request.get("entry_path") != str(entry.resolve())
                or request.get("entry_sha256") != hashlib.sha256(entry.read_bytes()).hexdigest()
            ):
                raise ValueError("actual worker import provenance mismatch")
            self.discover(worker)
            self.event(
                "worker_identity_verified",
                members=[m.document() for m in self.session.members],
                pre_ack_sdk_imports=request["pre_ack_sdk_imports"],
                entry_path=request["entry_path"],
                entry_sha256=request["entry_sha256"],
                engine_sha256=request["module_sha256"],
            )
            if self.deny_worker:
                self.event("worker_ack_denied", reason="frozen nonquantum verification boundary")
                raise ValueError("verification denied worker readiness")
            self.acknowledged = True
            response["worker"] = worker.document()
            response["expires_at"] = min(
                self.wall_expiry, time.time() + max(0, self.compute_at + 20 - now)
            )
            self.event("worker_acknowledged", identity=worker.document())
        elif command == "finalized":
            if self.reserved_at is None:
                raise ValueError("finalization before admission")
            persisted = request.get("result_persisted") is True
            sealed = request.get("seal") is True
            result_path = self.state / "attempts" / self.attempt / "result.json"
            if persisted:
                digest = hashlib.sha256(result_path.read_bytes()).hexdigest()
                if digest != request.get("result_sha256"):
                    raise ValueError("final result integrity mismatch")
            if sealed:
                if not persisted:
                    raise ValueError("seal without persisted result")
                seal = json.loads((result_path.parent / "seal.json").read_text())
                if seal.get("attempt_id") != self.attempt or seal.get("result_sha256") != digest:
                    raise ValueError("completion seal integrity mismatch")
            if not persisted or not sealed:
                self.event("finalization_failed")
            self.finished = True
            self.event(
                "attempt_finalized",
                result_persisted=request.get("result_persisted"),
                seal=request.get("seal"),
            )
        else:
            raise ValueError("unsupported guardian command")
        return response

    def run(self):
        runtime = Path(tempfile.mkdtemp(prefix="ajg-", dir="/private/tmp"))
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(runtime / "s"))
        os.chmod(runtime / "s", 0o600)
        listener.listen(2)
        listener.settimeout(0.03)
        atomic_record(self.state / "binding-request.json", self.expected)
        self.wall_expiry = time.time() + 45
        config = {
            "socket": str(runtime / "s"),
            "nonce": self.nonce,
            "attempt_id": self.attempt,
            "guardian": identity(os.getpid(), "guardian", self.nonce).document(),
            "expires_at": self.wall_expiry,
            "fixture": self.fixture,
            "root": str(self.root),
            "state": str(self.state),
            "verification": self.verification,
            "binding": self.expected,
        }
        atomic_record(self.state / "session.json", config)
        env = {
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(self.root / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            **{
                k: "1"
                for k in [
                    "OMP_NUM_THREADS",
                    "OPENBLAS_NUM_THREADS",
                    "MKL_NUM_THREADS",
                    "RAYON_NUM_THREADS",
                    "VECLIB_MAXIMUM_THREADS",
                ]
            },
        }
        command = [
            sys.executable,
            "-m",
            "quantum_workload_studio.api.guarded_application",
            str(self.state / "session.json"),
        ]
        failure = None
        try:
            self.origin = time.monotonic()
            with (
                (self.state / "application.stdout").open("xb") as out,
                (self.state / "application.stderr").open("xb") as err,
            ):
                self.parent = subprocess.Popen(
                    command,
                    cwd=self.root,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                    close_fds=True,
                )
            parent = identity(self.parent.pid, "parent", self.nonce)
            self.session = ForegroundSession(
                parent, self.nonce, enabled=True, deadline_s=45, policy="application"
            )
            self.session.started = self.origin
            self.event(
                "launched",
                command=command,
                parent=parent.document(),
                guardian=config["guardian"],
                allocations=PROTOCOL["allocations_s"],
            )
            while self.parent.poll() is None:
                self.monitor_topology()
                now = time.monotonic()
                if self.ready_at is None and now >= self.origin + 5:
                    raise TimeoutError("server readiness exceeded5s")
                if (
                    self.ready_at is not None
                    and self.compute_at is None
                    and now >= self.ready_at + 8
                ):
                    raise TimeoutError("operator admission exceeded8s")
                if now >= self.origin + 40 or (
                    self.compute_at is not None and now >= self.compute_at + 27
                ):
                    raise TimeoutError("application finalization envelope expired")
                try:
                    connection, _ = listener.accept()
                except socket.timeout:
                    continue
                with connection:
                    connection.settimeout(1)
                    data = b""
                    try:
                        while not data.endswith(b"\n") and len(data) <= 65536:
                            part = connection.recv(65536)
                            if not part:
                                break
                            data += part
                        response = self.handle(json.loads(data))
                    except Exception as error:
                        self.event("rpc_denied", type=type(error).__name__, message=str(error))
                        response = {
                            "ok": False,
                            "nonce": self.nonce,
                            "attempt_id": self.attempt,
                            "expires_at": self.wall_expiry,
                        }
                    try:
                        connection.sendall(json.dumps(response).encode() + b"\n")
                    except (BrokenPipeError, ConnectionResetError):
                        self.event("client_disconnected")
            self.event("application_exited", exitcode=self.parent.returncode)
        except BaseException as error:
            failure = {"type": type(error).__name__, "message": str(error)}
            self.event("session_failed", **failure)
        finally:
            # Source-reviewed fixed topology. Register pre-ack known children before stopping P.
            if self.session is not None:
                if same_process(self.session.parent):
                    for child in psutil.Process(self.parent.pid).children(recursive=True):
                        if child.pid not in {m.pid for m in self.session.members}:
                            # Only known tracker may exist without the worker-ready registration.
                            member = identity(child.pid, "resource_tracker", self.nonce)
                            try:
                                self.session.register(member)
                            except ValueError:
                                self.registry_safe = False
                                self.event("unknown_child", pid=child.pid)
                if live(self.session.parent):
                    if same_process(self.session.parent):
                        os.kill(self.parent.pid, signal.SIGTERM)
                    try:
                        self.parent.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass
                final = self.session.cleanup()
                self.parent.wait(timeout=1)
            else:
                final = []
            listener.close()
            (runtime / "s").unlink(missing_ok=True)
            runtime.rmdir()
            record = {
                "failure": failure,
                "finished": self.finished,
                "verification": self.verification,
                "members": final,
                "registry_safe": self.registry_safe,
                "guardian_actions": self.session.actions if self.session else [],
                "elapsed_s": time.monotonic() - self.origin,
                "parent_exit": self.parent.returncode if self.parent else None,
                "native_parent_death_cleanup_claimed": False,
            }
            atomic_record(self.state / "guardian-result.json", record)
        return (
            0
            if failure is None
            and self.finished
            and self.registry_safe
            and not any(m["live"] for m in final)
            else 1
        )


def main():
    parser = argparse.ArgumentParser(description="Private fixed loopback single-attempt guardian")
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--authorization-dir", required=True)
    parser.add_argument("--fixture", choices=["B0", "B1"], required=True)
    parser.add_argument("--session-nonce", required=True)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--verification-nonquantum", action="store_true")
    parser.add_argument("--deny-worker-readiness", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[3]
    return Guardian(
        root,
        args.state_dir,
        args.authorization_dir,
        args.fixture,
        args.session_nonce,
        args.attempt_id,
        verification=args.verification_nonquantum,
        deny_worker=args.deny_worker_readiness,
    ).run()


if __name__ == "__main__":
    raise SystemExit(main())
