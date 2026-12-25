"""Fail closed on older releases and on unverified same-version snapshots."""

import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from scripts.verify_pillow import verify_source

ROOT = Path(__file__).parents[2]
VERSION = "13.1.0.dev0"
PIN = next(
    line.removeprefix("Pillow @ ")
    for line in (ROOT / "web/backend/requirements-pillow.txt").read_text().splitlines()
    if line.startswith("Pillow @ ")
)
URL, DIGEST = PIN.split("#sha256=")


def test_image_extras_reject_affected_releases():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    for name in ("dev", "convert", "convert-fallback", "draw"):
        extras = map(Requirement, project["optional-dependencies"][name])
        (pillow,) = [item for item in extras if item.name.lower() == "pillow"]
        assert "13.0.0" not in pillow.specifier
        assert VERSION in pillow.specifier
        assert "13.1.0" in pillow.specifier


def test_archive_provenance():
    origin = {"url": URL, "archive_info": {"hashes": {"sha256": DIGEST}}}
    verify_source(VERSION, origin, PIN)
    for version, source in [
        ("13.0.0", origin),
        (VERSION, {}),
        (VERSION, {**origin, "url": "https://example.invalid/fake"}),
        (VERSION, {**origin, "archive_info": {"hashes": {"sha256": "0" * 64}}}),
    ]:
        with pytest.raises(ValueError, match="pinned"):
            verify_source(version, source, PIN)
