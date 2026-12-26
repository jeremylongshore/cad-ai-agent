"""Tests for the distribution manifest guard."""

import os
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
from scripts.verify_dist import DRAWINGS, find_forbidden_members, verify_archive

ROOT = Path(__file__).resolve().parents[2]


def test_generated_frontend_members_are_rejected() -> None:
    names = [
        "cad_dxf_agent-0.13.0/src/cad_dxf_agent/__init__.py",
        "cad_dxf_agent-0.13.0/web/frontend/node_modules/react/index.js",
        "cad_dxf_agent-0.13.0/web/frontend/dist/index.html",
    ]

    assert find_forbidden_members(names) == names[1:]


def test_frontend_source_is_allowed() -> None:
    names = ["cad_dxf_agent-0.13.0/web/frontend/src/App.jsx"]

    assert find_forbidden_members(names) == []


def test_local_tracker_cache_and_dotenv_are_excluded():
    names = [
        ".beads",
        "cad_dxf_agent-0.12.0/.beads-credential-key",
        "cad_dxf_agent-0.12.0/.beads/backup/issues.jsonl",
        ".import_linter_cache/graph.json",
        "cad_dxf_agent-0.12.0/uv.lock",
        "nested/.beads/dolt-server.log",
        ".env",
        ".env/lib/example.py",
        "web/frontend/.env.test",
        "cad_dxf_agent-0.12.0/.env.local",
    ]
    assert find_forbidden_members(names) == names


def test_documented_env_template_and_similar_names_are_allowed():
    names = [
        "cad_dxf_agent-0.12.0/.env.example",
        ".beads-guide.md",
        "frontend/environment.py",
        "web/frontend/package-lock.json",
        "cad_dxf_agent/examples/office/issued.dxf",
    ]
    assert find_forbidden_members(names) == []


def test_git_export_preserves_both_hatchling_ignore_files(tmp_path):
    # Exercise Git's actual export rules without relying on a particular HEAD.
    for name in (".gitattributes", ".gitignore", ".hgignore"):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())

    # Pre-commit can set GIT_INDEX_FILE to the caller's real index.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, env=env)

    git("init", "-q")
    git("add", "-f", ".gitattributes", ".gitignore", ".hgignore")
    tree = git("write-tree").decode().strip()
    git("archive", "--output=export.tar", tree)
    with tarfile.open(tmp_path / "export.tar") as archive:
        for name in (".gitignore", ".hgignore"):
            assert archive.extractfile(name).read() == (ROOT / name).read_bytes()


@pytest.mark.parametrize("substitute", [None, ".gitignore", ".hgignore"])
def test_sdist_requires_project_ignore_files(tmp_path, substitute):
    target = tmp_path / "cad_dxf_agent-1.0.0.tar.gz"
    external = tmp_path / "external"
    external.write_text("# parent rules\n*.dxf\n", encoding="utf-8")
    with tarfile.open(target, "w:gz") as archive:
        for name in [".gitignore", ".hgignore", *(f"src/cad_dxf_agent/{d}" for d in DRAWINGS)]:
            original = external if name == substitute else ROOT / name
            archive.add(original, f"cad_dxf_agent-1.0.0/{name}")
    failures = verify_archive(target, ROOT)
    if substitute:
        assert failures == [f"differs from checkout: cad_dxf_agent-1.0.0/{substitute}"]
    else:
        assert failures == []


def test_wheel_reports_missing_and_changed_examples(tmp_path):
    target = tmp_path / "office.whl"
    with zipfile.ZipFile(target, "w") as archive:
        for drawing in DRAWINGS:
            name = f"cad_dxf_agent/{drawing}"
            if drawing == "examples/slab/slab.pdf":
                continue
            if drawing == "examples/office/issued.dxf":
                archive.writestr(name, b"changed")
            else:
                archive.write(ROOT / "src" / name, name)
    failures = verify_archive(target, ROOT)
    assert len(failures) == 2
    assert any("issued.dxf" in failure for failure in failures)
    assert any("slab.pdf" in failure for failure in failures)
