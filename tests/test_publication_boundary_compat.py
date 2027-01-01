"""Publication-boundary regressions retained from the earlier archive utility."""

import importlib.util
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "publication_compat", Path(__file__).parents[1] / "scripts/create_publication_archive.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_curated_export_retains_hidden_config_and_omits_private_evidence(tmp_path):
    approved = sorted(module.REQUIRED)
    entries = {p: b"configuration\n" for p in approved}
    unapproved = {
        "evidence/private.log": b"private",
        "src/unapproved.py": b"unapproved",
        "frontend/node_modules/pkg/a": b"installed",
    }
    # Exact inventory rejects arbitrary additions even beneath a normally technical directory.
    with pytest.raises(ValueError, match="inventory"):
        module.build(tmp_path / "bad.zip", entries | unapproved, approved, "synthetic fixture")
    result = module.build(tmp_path / "public.zip", entries, approved, "synthetic fixture")
    with zipfile.ZipFile(tmp_path / "public.zip") as z:
        assert all(module.archive.PREFIX + p in z.namelist() for p in module.archive.REQUIRED)
        assert not any(
            "private.log" in p or "node_modules" in p or "unapproved.py" in p for p in z.namelist()
        )
        assert module.archive.PREFIX + "ARCHIVE_MANIFEST.json" in z.namelist()
    module.archive.verify(tmp_path / "public.zip", result)


@pytest.mark.parametrize("data", [b"/" + b"Users/developer/private", b"ghp_" + b"A" * 36])
def test_publication_scan_refuses_private_markers(data):
    with pytest.raises(ValueError, match="marker"):
        module.scan({"README.md": data})


def test_publication_scan_refuses_username_and_oversized_text():
    with pytest.raises(ValueError, match="confidential"):
        module.scan({"README.md": b"local-developer"}, private_terms=[b"local-developer"])
    with pytest.raises(ValueError, match="size"):
        module.scan({"README.md": b"x" * (12 * 1024**2 + 1)})
