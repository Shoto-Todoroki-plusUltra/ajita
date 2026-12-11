"""Publication inventory and actual archive contracts; synthetic security inputs."""

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "publication_archive", Path(__file__).parents[1] / "scripts/create_publication_archive.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def files():
    return {name: b"configuration\n" for name in module.REQUIRED} | {
        "src/example.py": b"# example\n",
        "docs/example.md": b"# Usage\n",
    }


def test_required_license_documentation_and_exact_payload(tmp_path):
    entries = files()
    entries["LICENSE"] = b"Apache License, Version 2.0\n"
    result = module.build(tmp_path / "source.zip", entries, list(entries), "synthetic-test")
    with zipfile.ZipFile(tmp_path / "source.zip") as z:
        assert z.testzip() is None
        assert set(z.namelist()) == {module.archive.PREFIX + n for n in entries} | {
            module.archive.EMBEDDED
        }
        assert z.read(module.archive.PREFIX + "LICENSE") == entries["LICENSE"]
    module.archive.verify(tmp_path / "source.zip", result)


@pytest.mark.parametrize(
    "missing", ["LICENSE", "ATTRIBUTION.md", "CONTRIBUTING.md", "SECURITY.md", "ruff.toml"]
)
def test_required_root_file_cannot_be_omitted(tmp_path, missing):
    entries = files()
    del entries[missing]
    with pytest.raises(ValueError, match="required"):
        module.build(tmp_path / "source.zip", entries, list(entries), "synthetic-test")


@pytest.mark.parametrize(
    "name",
    [
        "src/unapproved.py",
        "tests/private.json",
        "frontend/private.md",
        "scripts/private.py",
        "evidence/private.csv",
    ],
)
def test_unapproved_nested_paths_never_enter_export(tmp_path, name):
    entries = files()
    approved = list(entries)
    entries[name] = b"unapproved"
    with pytest.raises(ValueError, match="differ"):
        module.build(tmp_path / "source.zip", entries, approved, "synthetic-test")


@pytest.mark.parametrize(
    "name",
    [
        "AGENTS.md",
        "docs/CODEX_START_PROMPT.md",
        "docs/PHASE3_EXPERIMENT_PROTOCOL.md",
        "docs/manuscript.md",
        "res/private.md",
        "recovered-documents/private.md",
        "__MACOSX/x",
        "._README.md",
        "frontend/node_modules/x.js",
        ".DS_Store",
        ".git/config",
        "../escape",
        "/absolute",
        "..\\escape",
        "C:\\private",
        "docs//ambiguous.md",
        ".env",
        "build/output",
    ],
)
def test_unsafe_or_private_paths_refused(tmp_path, name):
    entries = files() | {name: b"not publishable"}
    with pytest.raises(ValueError, match="unsafe"):
        module.build(tmp_path / "source.zip", entries, list(entries), "synthetic-test")


@pytest.mark.parametrize(
    "data",
    [
        b"ghp_" + b"A" * 36,
        b"-----BEGIN " + b"PRIVATE KEY-----",
        b"https://" + b"user:password@example.invalid/",
        b"/" + b"Users/" + b"synthetic/private",
    ],
)
def test_synthetic_confidential_markers_refused(tmp_path, data):
    entries = files() | {"docs/example.md": data}
    with pytest.raises(ValueError, match="confidential"):
        module.build(tmp_path / "source.zip", entries, list(entries), "synthetic-test")


def test_unexpected_zip_member_and_hash_tampering(tmp_path):
    entries = files()
    path = tmp_path / "source.zip"
    result = module.build(path, entries, list(entries), "synthetic-test")
    altered = json.loads(json.dumps(result))
    altered["members_sha256"][module.archive.PREFIX + "LICENSE"] = "0" * 64
    with pytest.raises(ValueError, match="hash"):
        module.archive.verify(path, altered)
    with zipfile.ZipFile(path, "a") as z:
        z.writestr(module.archive.PREFIX + "unexpected", "unexpected")
    with pytest.raises(ValueError, match="member set"):
        module.archive.verify(path, result)


def test_actual_candidate_inventory_contains_essential_files():
    root = Path(__file__).parents[1]
    data = json.loads((root / "publication-files.json").read_text())
    module.validate_inventory(data["files"])
    assert module.REQUIRED <= set(data["files"])


def test_complete_candidate_export_matches_reviewed_inventory(tmp_path):
    root = Path(__file__).parents[1]
    inventory = json.loads((root / "publication-files.json").read_text())["files"]
    result = module.export(root, tmp_path / "candidate.zip")
    with zipfile.ZipFile(tmp_path / "candidate.zip") as z:
        assert set(z.namelist()) == {module.archive.PREFIX + n for n in inventory} | {
            module.archive.EMBEDDED
        }
        for name in inventory:
            assert z.read(module.archive.PREFIX + name) == (root / name).read_bytes()
        assert b"Apache License" in z.read(module.archive.PREFIX + "LICENSE")
        manifest = json.loads(z.read(module.archive.EMBEDDED))
        assert manifest["source_selection"] == "reviewed publication inventory"
        assert "untracked files" not in manifest["exclusions"]
    module.archive.verify(tmp_path / "candidate.zip", result)
