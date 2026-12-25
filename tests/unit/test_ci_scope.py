"""Exercise the CI classifier against real Git objects and the summaries against job results."""

import subprocess
from pathlib import Path

import pytest
import yaml
from scripts.ci.check_scope import scope, validate

ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit():
    git("add", "-A")
    git("-c", "user.name=CI", "-c", "user.email=ci@example.org", "commit", "-qm", "fixture")
    return git("rev-parse", "HEAD")


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    git("init", "-q")
    for name in ("AGENTS.md", "CLAUDE.md", "README.md", "CHANGELOG.md", "geometry.py"):
        Path(name).write_text("original")
    return commit()


def test_diff_uses_entire_range_and_packaging_takes_precedence(base):
    assert scope(base) == "full"
    Path("AGENTS.md").write_text("new guide")
    commit()
    assert scope(base) == "guides"
    Path("README.md").write_text("new installation")
    commit()
    assert scope(base) == "package"
    Path("geometry.py").write_text("changed source")
    commit()
    Path("CLAUDE.md").write_text("last edit")
    commit()
    assert scope(base) == "full"


@pytest.mark.parametrize("change", ["delete", "rename", "new", "odd", "mode"])
def test_unrecognized_changes_expand_even_alongside_docs(base, change):
    Path("CHANGELOG.md").write_text("new release")
    guide = Path("AGENTS.md")
    if change == "delete":
        guide.unlink()
    elif change == "rename":
        guide.rename("GEMINI.md")
    elif change == "mode":
        git("config", "core.filemode", "true")
        guide.chmod(0o755)
    else:
        Path("README.md\n" if change == "odd" else "GEMINI.md").write_text("new")
    commit()
    assert scope(base) == "full"


@pytest.mark.parametrize("unknown", ["", "0" * 40, "HEAD^", "--help"])
def test_missing_or_bad_base_runs_everything(base, unknown):
    Path("AGENTS.md").write_text("new")
    commit()
    assert scope(unknown) == "full"


@pytest.mark.parametrize(
    "workflow,selector,file",
    [
        ("ci", "drift-check", "ci.yml"),
        ("wheel", "scope", "installed-example.yml"),
    ],
)
@pytest.mark.parametrize("selected", ["guides", "package", "full"])
@pytest.mark.parametrize("push", [True, False])
def test_summary_checks_every_workflow_job(workflow, selector, file, selected, push):
    jobs = yaml.safe_load((ROOT / ".github/workflows" / file).read_text())["jobs"]
    summary = jobs.pop(f"{workflow}-summary")
    assert summary["if"] == "always()"
    assert set(summary["needs"]) == jobs.keys()
    expected = {"drift-check", "audit-harness", "scope"}
    if selected != "guides":
        expected.add("installed-example")
    if selected == "full":
        expected.update(["test", "lint", "frontend-lint", "typecheck"])
        if push:
            expected.add("benchmark")
    needs = {job: {"result": "success" if job in expected else "skipped"} for job in jobs}
    needs[selector]["outputs"] = {"scope": selected}
    validate(workflow, needs, push)
    for job in jobs:
        with pytest.raises((ValueError, KeyError)):
            validate(workflow, {k: v for k, v in needs.items() if k != job}, push)
        for result in ("failure", "cancelled", "skipped" if job in expected else "success"):
            with pytest.raises(ValueError):
                validate(workflow, {**needs, job: {**needs[job], "result": result}}, push)
    needs[selector]["outputs"]["scope"] = ""
    with pytest.raises(ValueError):
        validate(workflow, needs, push)
