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


def test_pin_is_parseable_as_an_archive_and_preserves_previous_verified_installs():
    assert URL.endswith(".tar.gz")
    commit = URL.rsplit("/", 1)[1].removesuffix(".tar.gz")
    legacy = f"https://codeload.github.com/python-pillow/Pillow/tar.gz/{commit}"
    origin = {"url": legacy, "archive_info": {"hashes": {"sha256": DIGEST}}}
    verify_source(VERSION, origin, PIN)
    with pytest.raises(ValueError, match="pinned"):
        verify_source(VERSION, {**origin, "url": legacy.removesuffix(commit) + "0" * 40}, PIN)
    with pytest.raises(ValueError, match="pinned"):
        verify_source(VERSION, origin, PIN.replace(DIGEST, "0" * 64))


@pytest.mark.parametrize("info", [{}, None, {"hashes": {}}, {"hashes": {"sha256": ""}}])
def test_installer_must_record_hash_even_for_correct_url(info):
    with pytest.raises(ValueError, match="did not record"):
        verify_source(VERSION, {"url": URL, "archive_info": info}, PIN)


def test_missing_provenance_gives_a_targeted_repair(monkeypatch):
    from types import SimpleNamespace

    from scripts import verify_pillow

    dist = SimpleNamespace(version=VERSION, read_text=lambda name: '{"url":"' + URL + '"}')
    monkeypatch.setattr(verify_pillow, "distribution", lambda name: dist)
    with pytest.raises(SystemExit) as stopped:
        verify_pillow.main()
    message = str(stopped.value)
    assert "did not record" in message
    assert "--force-reinstall --no-deps -r web/backend/requirements-pillow.txt" in message
    assert "python scripts/verify_pillow.py" in message
