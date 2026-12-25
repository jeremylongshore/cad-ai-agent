"""Fail closed on older releases and on unverified same-version snapshots."""

import base64
import hashlib
import tomllib
from importlib.metadata import Distribution
from pathlib import Path
from types import ModuleType

import pytest
from packaging.requirements import Requirement
from scripts import verify_pillow
from scripts.verify_pillow import verify_modules, verify_source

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

    dist = SimpleNamespace(version=VERSION, read_text=lambda name: '{"url":"' + URL + '"}')
    monkeypatch.setattr(verify_pillow, "distribution", lambda name: dist)
    with pytest.raises(SystemExit) as stopped:
        verify_pillow.main()
    message = str(stopped.value)
    assert "did not record" in message
    assert "--force-reinstall --no-deps -r web/backend/requirements-pillow.txt" in message
    assert "python scripts/verify_pillow.py" in message


def test_verified_metadata_cannot_mask_a_stale_import(monkeypatch):
    import PIL

    # Isolate the runtime check from the test runner's installation method.
    monkeypatch.setattr(verify_pillow, "verify_source", lambda *args: None)
    monkeypatch.setattr(PIL, "__version__", "13.0.0")
    with pytest.raises(SystemExit, match=r"Imported Pillow 13\.0\.0.*") as stopped:
        verify_pillow.main()
    assert "PYTHONPATH" in str(stopped.value)


def test_native_module_must_belong_to_the_verified_installation(tmp_path, monkeypatch):
    from PIL import _imagingmath

    monkeypatch.setattr(verify_pillow, "verify_source", lambda *args: None)
    stray = tmp_path / Path(_imagingmath.__file__).name
    stray.write_bytes(Path(_imagingmath.__file__).read_bytes())
    monkeypatch.setattr(_imagingmath, "__file__", str(stray))
    with pytest.raises(SystemExit, match=r"PIL\._imagingmath loaded from outside"):
        verify_pillow.main()


def test_installed_module_must_match_its_record(tmp_path):
    package = tmp_path / "PIL"
    package.mkdir()
    path = package / "ImageMath.py"
    path.write_bytes(b"# installed")
    digest = (
        base64.urlsafe_b64encode(hashlib.sha256(path.read_bytes()).digest()).decode().strip("=")
    )
    metadata = tmp_path / "pillow.dist-info"
    metadata.mkdir()
    record = metadata / "RECORD"
    record.write_text(f"PIL/ImageMath.py,sha256={digest},11\n")
    dist = Distribution.at(metadata)
    module = ModuleType("PIL.ImageMath")
    module.__file__ = str(path)
    verify_modules(dist, module)
    path.write_bytes(b"# rewritten")
    with pytest.raises(ValueError, match="differs from its installation record"):
        verify_modules(dist, module)
    record.write_text("PIL/ImageMath.py,,\n")
    with pytest.raises(ValueError, match="Missing installed SHA-256"):
        verify_modules(dist, module)
