"""Export only the reviewed files named in publication-files.json.

The general review archive utility is not a publication boundary. This wrapper
validates the explicit inventory and scans selected content before using its ZIP
integrity/manifest implementation. It does not copy Git history or installed tools.
"""

import argparse
import importlib.util
import json
import re
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "review_archive", Path(__file__).with_name("create_review_archive.py")
)
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)
REQUIRED = archive.REQUIRED | {
    "LICENSE",
    "ATTRIBUTION.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "ruff.toml",
    "README.md",
    "pyproject.toml",
    "publication-files.json",
}
PRIVATE_NAMES = {"AGENTS.md", "PROJECT_BRIEF.md", "CODEX_START_PROMPT.md"}


def safe_public_path(name):
    p = Path(name)
    return (
        archive.safe_path(name)
        and "\\" not in name
        and ":" not in name
        and name == p.as_posix()
        and p.name not in PRIVATE_NAMES
        and not p.name.startswith("._")
        and not any(
            part in {"res", "recovered-documents", "__MACOSX", ".DS_Store"} for part in p.parts
        )
        and not any(
            word in p.name.lower()
            for word in [
                "manuscript",
                "phase3_experiment_protocol",
                "decision_gate",
                "admissions_brief",
            ]
        )
    )


def validate_inventory(names):
    if (
        type(names) is not list
        or any(type(n) is not str for n in names)
        or len(names) != len(set(names))
    ):
        raise ValueError("publication inventory must contain unique string paths")
    if not REQUIRED <= set(names):
        raise ValueError("required publication documentation/configuration missing")
    if any(not safe_public_path(n) for n in names):
        raise ValueError("unsafe or private publication path")
    return names


def scan(entries, *, private_terms=()):
    patterns = [
        rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        rb"(?:ghp_|github_pat_|sk-proj-|xoxb-)[A-Za-z0-9_-]{24,}",
        rb"https?://[^\s/:]+:[^\s/@]+@",
        rb"/" + rb"Users/[^/\s\"']+",
    ]
    for name, data in entries.items():
        if len(data) > 12 * 1024**2:
            raise ValueError("publication member exceeds review size limit")
        if name.endswith(".png"):
            continue  # Screenshots require separate pixel/metadata review.
        if any(term in data for term in private_terms):
            raise ValueError(f"confidential marker in publication member: {name}")
        if any(re.search(pattern, data) for pattern in patterns):
            raise ValueError(f"confidential marker in publication member: {name}")


def build(output, entries, approved, provenance):
    validate_inventory(approved)
    if set(entries) != set(approved):
        raise ValueError("entries differ from approved publication inventory")
    scan(entries)
    return archive.build(output, entries, provenance, selection="reviewed publication inventory")


def export(root, output):
    root = Path(root).resolve()
    inventory = json.loads((root / "publication-files.json").read_text())
    names = validate_inventory(inventory["files"])
    entries = {}
    for name in names:
        path = root / name
        if path.is_symlink() or not path.is_file() or root not in path.resolve().parents:
            raise ValueError("publication member must be an ordinary in-root file")
        entries[name] = path.read_bytes()
    return build(output, entries, names, inventory["source_provenance"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = export(args.root, args.output)
    print(
        json.dumps(
            {
                "archive": str(args.output),
                "sha256": result["archive_sha256"],
                "members": len(result["members_sha256"]),
                "verified": True,
            },
            indent=2,
        )
    )
