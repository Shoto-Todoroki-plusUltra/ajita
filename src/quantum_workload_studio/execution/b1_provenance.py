"""Source manifest integrity and fail-closed reporting admission. No Git discovery."""

import hashlib
import json
from pathlib import Path, PurePosixPath

from quantum_workload_studio.execution.b1_journal import (
    approved_predecessor,
    canonical,
    evidence_report,
    persist_result,
)

SOURCE_ROOTS = ("src", "scripts", "tests", "examples", "requirements")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_candidate(root):
    root = Path(root).resolve()
    manifest = json.loads((root / "SOURCE_MANIFEST.json").read_text())
    identity = manifest.pop("candidate_id")
    if manifest.get("schema_version") != 1 or manifest.get("kind") != "ajita_public_source":
        raise ValueError("unsupported candidate identity")
    if hashlib.sha256(canonical(manifest)).hexdigest() != identity:
        raise ValueError("candidate manifest identity mismatch")
    paths = set()
    for entry in manifest["files"]:
        path = PurePosixPath(entry["path"])
        if path.is_absolute() or ".." in path.parts or str(path) in paths:
            raise ValueError("unsafe/duplicate candidate path")
        paths.add(str(path))
        file = root / path
        if file.is_symlink() or not file.resolve().is_relative_to(root):
            raise ValueError("candidate symlink/outside root")
        if file.stat().st_size != entry["bytes"] or digest(file) != entry["sha256"]:
            raise ValueError("candidate source inventory mismatch: " + str(path))
    # Runtime output is outside these source roots. Extra executable/source inputs fail closed.
    for directory in SOURCE_ROOTS:
        for file in (root / directory).rglob("*"):
            if (
                file.is_file()
                and "__pycache__" not in file.parts
                and str(file.relative_to(root)) not in paths
            ):
                raise ValueError("uninventoried candidate source: " + str(file.relative_to(root)))
    return {
        "candidate_id": identity,
        "accepted_source_baseline_commit": manifest["public_baseline_commit"],
        "source_inventory": manifest["files"],
        "source_commit": None,
        "source_commit_note": "manifest-bound uncommitted source tree; no ancestor Git commit attribution",
    }


def seal_report(root, output, name):
    """Only called after final result writing and console reporting both succeeded."""
    output = Path(output)
    result = output / f"{name}-result.json"
    source = verify_candidate(root)
    marker = {
        "schema_version": 1,
        "fixture": name,
        "report_complete": True,
        "result_sha256": digest(result),
        "candidate_id": source["candidate_id"],
    }
    persist_result(output / f"{name}-report-complete.json", marker)


def admit_predecessor(root, output, expected_options, expected_fixture_sha):
    """Re-read fixed local journal/result/seal; missing or contradictory data deny B1."""
    output = Path(output)
    source = verify_candidate(root)
    result_path = output / "B0-result.json"
    previous = json.loads(result_path.read_text())
    seal = json.loads((output / "B0-report-complete.json").read_text())
    fresh = evidence_report(output / "B0-journal")
    if not (
        seal.get("schema_version") == 1
        and seal.get("fixture") == "B0"
        and seal.get("report_complete") is True
        and seal.get("result_sha256") == digest(result_path)
        and seal.get("candidate_id") == source["candidate_id"]
        and previous.get("fixture") == "B0"
        and previous.get("fixture_sha256") == expected_fixture_sha
        and previous.get("options") == expected_options
        and fresh["attempt"].get("options") == expected_options
        and previous.get("instance_hash") == fresh["attempt"].get("instance_sha256")
        and previous.get("mapping", {}).get("artifact_sha256")
        == fresh["attempt"].get("artifact_sha256")
        and previous.get("provenance", {}).get("source_candidate", {}).get("candidate_id")
        == source["candidate_id"]
        and canonical(previous.get("evidence")) == canonical(fresh)
        and approved_predecessor(previous)
    ):
        raise ValueError(
            "B0 incomplete, contradictory, unsealed or mismatched: new owner review required"
        )
    return previous
