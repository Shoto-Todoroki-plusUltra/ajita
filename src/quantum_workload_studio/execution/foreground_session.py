"""Foreground-session identity and cleanup primitive. No execution admission.

Caller owns launch, readiness protocol and polling. Not a daemon or command API.
Non-adversarial, same-operator process ownership; PID/birth-time checks narrow PID reuse
risk but are not atomic kernel handles. Never permits genuine execution by itself.
"""

import os
import signal
import time
from dataclasses import asdict, dataclass

import psutil


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    born: float
    ppid: int
    pgid: int
    sid: int
    role: str
    nonce: str

    def document(self):
        return asdict(self)


def identity(pid, role, nonce):
    p = psutil.Process(pid)
    return ProcessIdentity(
        pid, p.create_time(), p.ppid(), os.getpgid(pid), os.getsid(pid), role, nonce
    )


def same_process(expected):
    """False for vanished/reused/changed-group processes; AccessDenied propagates."""
    try:
        actual = identity(expected.pid, expected.role, expected.nonce)
        return (actual.pid, actual.born, actual.pgid, actual.sid) == (
            expected.pid,
            expected.born,
            expected.pgid,
            expected.sid,
        )
    except (psutil.NoSuchProcess, ProcessLookupError):
        return False


def live(expected):
    if not same_process(expected):
        return False
    try:
        return psutil.Process(expected.pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


class ForegroundSession:
    """Explicit opt-in registry outside a dedicated owned session.

    This enables only process supervision, never a backend, sampler or HTTP path.
    The caller must register handshaken worker and any approved runtime helper
    before arming, bound its waits, and verify cleanup even on exceptions.
    """

    def __init__(self, parent, nonce, *, enabled=False, deadline_s=12, policy="probe"):
        if policy not in {"probe", "application"}:
            raise ValueError("unsupported foreground policy")
        cap = 12 if policy == "probe" else 45
        if not enabled or not nonce or not 0 < deadline_s <= cap:
            raise ValueError("explicit bounded foreground supervision required")
        if parent.role != "parent" or parent.nonce != nonce:
            raise ValueError("invalid parent identity")
        if parent.pid == os.getpid() or parent.pgid != parent.pid or parent.sid != parent.pid:
            raise ValueError("parent must lead an independent session")
        if parent.pgid == os.getpgrp() or not same_process(parent):
            raise ValueError("unowned or stale parent")
        self.parent, self.nonce = parent, nonce
        self.members = [parent]
        self.started = time.monotonic()
        self.deadline_s = deadline_s
        self.actions = []

    def register(self, member):
        if (
            member.nonce != self.nonce
            or member.role not in {"worker", "resource_tracker"}
            or member.ppid != self.parent.pid
            or member.pgid != self.parent.pgid
            or member.sid != self.parent.sid
            or member.born < self.parent.born
            or member.pid in {m.pid for m in self.members}
            or not same_process(self.parent)
            or not same_process(member)
        ):
            raise ValueError("invalid owned child readiness")
        if any(m.role == member.role for m in self.members):
            raise ValueError("process count exceeds foreground contract")
        actual = identity(member.pid, member.role, member.nonce)
        if actual.ppid != self.parent.pid:
            raise ValueError("child no longer belongs to parent")
        if member.role == "resource_tracker":
            argv = psutil.Process(member.pid).cmdline()
            if not any(
                arg.startswith("from multiprocessing.resource_tracker import main;main(")
                for arg in argv
            ):
                raise ValueError("unapproved runtime helper")
        self.members.append(member)

    def expired(self, now=None):
        return (time.monotonic() if now is None else now) >= self.started + self.deadline_s

    def terminate(self, member, *, reason):
        if member not in self.members:
            raise ValueError("refuse unregistered process")
        if not same_process(member):
            self.actions.append(
                {
                    "identity": member.document(),
                    "action": "not_signalled_stale_or_absent",
                    "reason": reason,
                }
            )
            return False
        if not live(member):
            self.actions.append(
                {"identity": member.document(), "action": "already_terminated", "reason": reason}
            )
            return False
        # Recheck immediately before signalling; no unrelated-process enumeration/kill.
        if not same_process(member):
            raise ValueError("identity changed before signal")
        try:
            os.kill(member.pid, signal.SIGKILL)
        except ProcessLookupError:
            return False
        self.actions.append(
            {
                "identity": member.document(),
                "action": "SIGKILL",
                "reason": reason,
                "monotonic": time.monotonic(),
            }
        )
        return True

    def cleanup(self):
        # Parent first prevents new children. Worker before runtime helper.
        for member in sorted(
            self.members, key=lambda m: {"parent": 0, "worker": 1, "resource_tracker": 2}[m.role]
        ):
            self.terminate(member, reason="external guardian cleanup")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and any(live(m) for m in self.members):
            time.sleep(0.01)
        return [
            {"identity": m.document(), "live": live(m), "same_identity_present": same_process(m)}
            for m in self.members
        ]
