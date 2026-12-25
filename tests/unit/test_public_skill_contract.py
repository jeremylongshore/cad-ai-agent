"""Regression tests for the public Agent Skill package."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "plugin" / "skills" / "cad-dxf-agent"


def _frontmatter() -> dict:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    _, raw, _ = text.split("---", 2)
    return yaml.safe_load(raw)


def test_skill_and_plugin_versions_match() -> None:
    manifest = json.loads((ROOT / "plugin" / ".claude-plugin" / "plugin.json").read_text())
    assert _frontmatter()["version"] == manifest["version"] == "0.3.0"


def test_skill_install_is_consent_bound_and_commit_pinned() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "ask for approval with `AskUserQuestion`" in text
    readme = (ROOT / "plugin" / "README.md").read_text(encoding="utf-8")
    revision = "f2b9cf3db195d68a572a86f34888f27d175513e7"
    source = f"git+https://github.com/jeremylongshore/cad-ai-agent.git@{revision}"
    for guide in (text, readme):
        commands = re.findall(r"^python -m pip install .+$", guide, re.MULTILINE)
        assert commands == [
            f'python -m pip install "cad-dxf-agent @ {source}"',
            "python -m pip install -r web/backend/requirements-pillow.txt "
            f'"cad-dxf-agent[draw] @ {source}"',
        ]
        assert commands[1] + "\npython scripts/verify_pillow.py" in guide
        assert "cad-analyze compare-takeoff --help" in guide
        assert "cad-analyze review-takeoff --help" in guide
    assert 'cad-ai-agent.git"' not in text
    assert "pip install cad-dxf-agent" not in text


def test_reference_uses_runtime_model_fields() -> None:
    text = (SKILL_DIR / "references" / "capabilities.md").read_text(encoding="utf-8")
    for field in (
        "rule_id",
        "entity_handles",
        "plain_description",
        "location_description",
        "inferred_type",
        "source_handles",
    ):
        assert f'"{field}"' in text
    assert '"context"' not in text
    assert '"label"' not in text


def test_skill_limits_compliance_claims() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "Screening, not certification" in text
    assert "one drawing unit equals one inch" in text
    assert "Empty `findings`/`issues` means no finding was produced" in text


def test_piped_plugin_json_preserves_legacy_and_non_bmp_text(monkeypatch):
    import io
    import sys

    from pydantic import BaseModel

    from cad_dxf_agent.cli.formatters import model_json

    class Narrative(BaseModel):
        description: str

    model = Narrative(description="Café — Ø50 隔壁 🏠")
    for encoding in ("cp1252", "ascii", "utf-8"):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding=encoding, write_through=True)
        with monkeypatch.context() as active:
            active.setattr(sys, "stdout", stream)
            print(model_json(model))
        assert json.loads(raw.getvalue().decode("utf-8")) == model.model_dump()
