"""Private local one-use reservation primitive; does not enable genuine execution.

No identity authentication, launcher, HTTP dispatch or authorization writer. The
reviewed foreground controller must independently establish expected bindings.
"""

import hashlib
import json
import math
import os
import stat
import time
from pathlib import Path

FIELDS = {
    "schema_version",
    "candidate_id",
    "fixture",
    "fixture_sha256",
    "options",
    "protocol_sha256",
    "environment",
    "session_nonce",
    "attempt_id",
    "expires_at",
    "maximum_attempts",
    "purpose",
}
BINDINGS = FIELDS - {"expires_at", "maximum_attempts", "schema_version"}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def private_directory(path):
    path = Path(path).absolute()
    for part in [*reversed(path.parents), path]:
        if part.is_symlink():
            raise ValueError("symlink authorization path")
    status = path.stat()
    if not stat.S_ISDIR(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077:
        raise ValueError("authorization directory must be private and operator owned")
    return path


def _reservation(directory, expected, *, session_verified=False, now=None, consume=True):
    """Reserve once before dispatch; never remove consumed.json after failure.

    session_verified is an internal prerequisite assertion, not an independently
    verified session and MUST NOT be used as a genuine-execution admission gate.
    The caller must establish the independent guardian lifecycle before reservation.
    """
    if session_verified is not True:
        raise ValueError("verified guardian session required")
    if not isinstance(expected, dict) or set(expected) != BINDINGS:
        raise ValueError("complete expected binding required")
    for key in BINDINGS - {"options", "environment"}:
        if not isinstance(expected[key], str) or not expected[key]:
            raise ValueError("invalid expected identity")
    if not isinstance(expected["options"], dict) or not isinstance(expected["environment"], dict):
        raise ValueError("invalid expected configuration")
    if expected["fixture"] not in {"B0", "B1"}:
        raise ValueError("unsupported fixture")
    root = private_directory(directory)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    directory_fd = os.open(root, flags)
    try:
        fd = os.open(
            "authorization.json", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory_fd
        )
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > 65536
                or info.st_nlink != 1
            ):
                raise ValueError("unsafe authorization file")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                raw = stream.read(65537)
        finally:
            os.close(fd)

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate authorization key")
                result[key] = value
            return result

        document = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(document, dict) or set(document) != FIELDS:
            raise ValueError("invalid authorization schema")
        if (
            type(document["schema_version"]) is not int
            or document["schema_version"] != 1
            or type(document["maximum_attempts"]) is not int
            or document["maximum_attempts"] != 1
        ):
            raise ValueError("authorization is not single use")
        expires = document["expires_at"]
        timestamp = time.time() if now is None else now
        if (
            type(expires) not in {int, float}
            or not math.isfinite(expires)
            or not math.isfinite(timestamp)
            or not timestamp < expires <= timestamp + 60
        ):
            raise ValueError("authorization expired or beyond bounded admission window")
        if canonical({k: document[k] for k in BINDINGS}) != canonical(expected):
            raise ValueError("authorization binding mismatch")
        record = {
            "schema_version": 1,
            "authorization_sha256": hashlib.sha256(raw).hexdigest(),
            "binding_sha256": hashlib.sha256(canonical(expected)).hexdigest(),
            "reserved_at": timestamp,
            "attempt_id": expected["attempt_id"],
        }
        if not consume:
            try:
                os.stat("consumed.json", dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                return record
            raise FileExistsError("authorization already consumed")
        # O_EXCL arbitrates concurrent consumers; even failed/partial writes consume.
        marker = os.open(
            "consumed.json",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
            dir_fd=directory_fd,
        )
        try:
            view = memoryview(canonical(record) + b"\n")
            while view:
                count = os.write(marker, view)
                if count <= 0:
                    raise OSError("consumption record write failed")
                view = view[count:]
            os.fsync(marker)
        finally:
            os.close(marker)
        os.fsync(directory_fd)
        return record
    finally:
        os.close(directory_fd)


def inspect_authorization(directory, expected, *, session_verified=False, now=None):
    """Read-only capability preflight. Does not reserve or permit dispatch."""
    return _reservation(
        directory, expected, session_verified=session_verified, now=now, consume=False
    )


def reserve(directory, expected, *, session_verified=False, now=None):
    """Atomic one-use reservation; successful inspection is never a substitute."""
    return _reservation(
        directory, expected, session_verified=session_verified, now=now, consume=True
    )
