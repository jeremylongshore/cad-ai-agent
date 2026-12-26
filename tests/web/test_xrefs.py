"""The web adapter accepts an uploaded set, never a server-side search root."""

import json
from pathlib import Path

import pytest

from cad_dxf_agent.cli.analyze import main

SETS = Path(__file__).parents[1] / "fixtures/revision/xrefs"


def payload(name):
    return {"archive": ("../../host.zip", (SETS / name).read_bytes(), "application/zip")}


@pytest.mark.parametrize(("name", "code"), [("repaired.zip", 0), ("circular.zip", 1)])
def test_exact_cli_workstation_agreement(client, tmp_path, name, code):
    response = client.post("/api/xrefs", files=payload(name), data={"host": "site.dxf"})
    assert response.status_code == 200, response.text
    report = tmp_path / "cli.json"
    assert (
        main(["xrefs", "site.dxf", "--archive", str(SETS / name), "--output", str(report)]) == code
    )
    assert response.content == report.read_bytes()


def test_unloaded_and_remapped_edges(client):
    response = client.post(
        "/api/xrefs",
        files=payload("circular.zip"),
        data={
            "host": "site.dxf",
            "unloaded": json.dumps([["site.dxf", "Survey"]]),
            "remaps": json.dumps([[r"C:\Issued\survey.dxf", "survey/rail.dxf"]]),
        },
    )
    assert response.status_code == 200
    edges = {ref["block"]: ref for ref in response.json()["references"]}
    assert edges["Survey"]["status"] == "unloaded"
    assert edges["Old"]["status"] == "resolved" and edges["Old"]["remapped"]


def test_no_filesystem_root_or_private_errors(client, tmp_path):
    source = tmp_path / "private.dxf"
    source.write_text("private")
    for data in [
        {"host": str(source)},
        {"host": "../private.dxf", "root": str(tmp_path)},
        {"host": "site.dxf", "remaps": '["malformed"]'},
    ]:
        result = client.post("/api/xrefs", files=payload("repaired.zip"), data=data)
        assert result.status_code == 422
        assert str(tmp_path) not in result.text
    result = client.post(
        "/api/xrefs", files={"archive": ("site.zip", b"broken")}, data={"host": "site.dxf"}
    )
    assert result.status_code == 422 and "references" not in result.json()
    assert source.read_text() == "private"


def test_requires_user(unauth_client, monkeypatch):
    monkeypatch.delenv("CAD_WEB_DEV_MODE", raising=False)
    assert (
        unauth_client.post(
            "/api/xrefs", files=payload("repaired.zip"), data={"host": "site.dxf"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    ("revision", "code"), [("extended.zip", 0), ("circular.zip", 1), (None, 0)]
)
def test_path_evidence_matches_installed_contract(client, tmp_path, revision, code):
    files = payload("repaired.zip")
    args = ["xrefs", "site.dxf", "--geometry", "--archive", str(SETS / "repaired.zip")]
    if revision:
        files["revision"] = payload(revision)["archive"]
        args += ["--compare-archive", str(SETS / revision)]
    response = client.post("/api/xrefs", files=files, data={"host": "site.dxf", "geometry": "true"})
    assert response.status_code == 200, response.text
    report = tmp_path / "paths.json"
    assert main([*args, "--output", str(report)]) == code
    assert response.content == report.read_bytes()
    assert response.json()["complete"] == (code == 0)
