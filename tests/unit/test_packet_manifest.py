"""Handoffs remain bound to source drawings across ZIP writers and review versions."""

import hashlib
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from cad_dxf_agent import __version__
from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.cli.packet import publish_packet, read_packet

ARCHIVE = Path(__file__).parents[1] / "fixtures/revision/table_names/sender-v13.zip"


@pytest.fixture(scope="module")
def delivery(tmp_path_factory):
    target = tmp_path_factory.mktemp("sender") / "handoff.zip"
    assert main(["review-takeoff", str(ARCHIVE), "--packet", str(target), "--with-manifest"]) == 0
    return target


def test_historical_review_survives_repacking(delivery, tmp_path):
    with ZipFile(delivery) as src:
        data = json.loads(src.read("manifest.json"))
        assert data["schema_version"] == 1 and data["kind"] == "dxf-review"
        assert len(data["artifacts"]) == 7
        for item in data["artifacts"]:
            payload = src.read(item["member"])
            assert item["byte_length"] == len(payload)
            assert item["sha256"] == hashlib.sha256(payload).hexdigest()
            assert item["generator"] == f"cad-dxf-agent/{__version__}"
            if item["role"] == "spreadsheet":
                assert item["sources"] == ["before.dxf", "after.dxf"]
        other = tmp_path / "stored.zip"
        with ZipFile(other, "x", ZIP_STORED) as dest:
            for name in reversed(src.namelist()):
                dest.writestr(name, src.read(name))
    assert other.read_bytes() != delivery.read_bytes()
    for path in (ARCHIVE, delivery, other):
        out = tmp_path / (path.stem + ".csv")
        args = ["review-takeoff", str(path), "--csv-file", str(out)]
        if path != ARCHIVE:
            args.append("--require-manifest")
        assert main(args) == 0
        with ZipFile(ARCHIVE) as issued:
            assert out.read_bytes() == issued.read("quantities.csv")
    prior = other.read_bytes()
    assert main(["review-takeoff", str(delivery), "--with-manifest", "--packet", str(other)]) == 2
    assert other.read_bytes() == prior


@pytest.mark.parametrize(
    "case",
    [
        "extra",
        "duplicate",
        "duplicate-field",
        "version",
        "length",
        "sources",
        "role",
        "highlights",
        "guide",
        "missing",
        "oversize",
        "generator",
    ],
)
def test_manifest_rejected_before_output(delivery, tmp_path, case):
    with ZipFile(delivery) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    raw = files["manifest.json"]
    if case == "extra":
        files["unexpected"] = b""
    elif case == "duplicate-field":
        files["manifest.json"] = b'{"schema_version":1,' + raw[1:]
    elif case == "missing":
        del files["changes.pdf"]
    elif case == "oversize":
        files["manifest.json"] = b" " * 65537
    elif case == "highlights":
        files["changes.pdf"] += b"altered"
    elif case == "guide":
        files["README.txt"] += b"altered"
    elif case != "duplicate":
        obj = json.loads(raw)
        if case == "version":
            obj["schema_version"] = 2
        else:
            item = next(a for a in obj["artifacts"] if a["role"] == "spreadsheet")
            key = "byte_length" if case == "length" else case
            item[key] = {"length": 0, "sources": [], "role": "guide", "generator": "unknown"}[case]
        files["manifest.json"] = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
    target = tmp_path / "damaged.zip"
    publish_packet(target, files)
    if case == "duplicate":
        with ZipFile(target, "a") as dest, pytest.warns(UserWarning, match="Duplicate"):
            dest.writestr("README.txt", files["README.txt"])
    csv = tmp_path / "result.csv"
    assert main(["review-takeoff", str(target), "--csv-file", str(csv)]) == 2
    assert not csv.exists()


def test_valid_manifest_never_replaces_source_verification(delivery, tmp_path, capsys):
    with ZipFile(delivery) as archive:
        files = {n: archive.read(n) for n in archive.namelist() if n != "manifest.json"}
    files["before.dxf"] = files["after.dxf"]
    target = tmp_path / "rehash.zip"
    publish_packet(target, files, manifest="dxf-review")
    csv = tmp_path / "result.csv"
    assert main(["review-takeoff", str(target), "--csv-file", str(csv)]) == 2
    assert "source hash differs" in capsys.readouterr().err
    assert not csv.exists()


def test_require_manifest_and_upload_limits(delivery):
    assert main(["review-takeoff", str(ARCHIVE), "--require-manifest"]) == 2
    assert main(["review-takeoff", str(ARCHIVE), "--with-manifest"]) == 2
    with (
        pytest.raises(ValueError, match="1024-byte limit"),
        read_packet(delivery, "dxf-review", max_member_bytes=1024),
    ):
        pytest.fail("oversized artifact accepted")
