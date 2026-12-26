"""Temporary IFC uploads and authenticated replay, with the native backend optional."""

import json
from pathlib import Path

import pytest
from web.backend import ifc

from cad_dxf_agent.bim import inventory_worker
from cad_dxf_agent.bim.bcf import verify_bcf
from cad_dxf_agent.bim.review import Review

SAMPLES = Path(inventory_worker.__file__).parent / "examples"
FILES = {
    "reference": ("../fixed.ifc", (SAMPLES / "beam.ifc").read_bytes()),
    "moving": ("fixed.ifc", (SAMPLES / "duct.ifc").read_bytes()),
}
MATRIX = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]


def call(client, action, options=None, saved=None):
    files = FILES.copy()
    if action == "inventory":
        del files["moving"]
    if saved:
        files["saved"] = ("review.json", saved)
    data = {"options": json.dumps(options)} if options is not None else {}
    return client.post("/api/ifc/" + action, files=files, data=data)


def test_ifc_access_and_missing_extra(unauth_client, monkeypatch):
    monkeypatch.delenv("CAD_WEB_DEV_MODE", raising=False)
    assert call(unauth_client, "inventory").status_code == 401


def test_ifc_refuses_unavailable_busy_malformed_and_large_inputs(client, monkeypatch):
    monkeypatch.setattr(ifc, "find_spec", lambda _: None)
    assert call(client, "inventory").status_code == 503
    monkeypatch.setattr(ifc, "find_spec", lambda _: True)
    with ifc._slot:
        assert call(client, "preview", MATRIX).status_code == 429
    assert call(client, "preview", [[10]]).status_code == 422
    assert call(client, "check", {}).status_code == 422
    assert call(client, "resume").status_code == 422
    assert call(client, "bcf", {"policy": {}}, b"{}").status_code == 422
    monkeypatch.setattr(ifc, "MAX_INPUT", 20)
    assert call(client, "inventory").status_code == 413


def test_ifc_workstation_preserves_counts_replays_and_downloads(client, tmp_path):
    pytest.importorskip("ifcopenshell")
    pytest.importorskip("OCP")
    source = call(client, "inventory").json()
    frame = call(client, "preview", MATRIX).json()
    assert frame["reference"]["source_sha256"] == source["source_sha256"]
    assert not frame["alignment_confirmed"]
    request = {"transform": MATRIX, "confirmation": "0" * 64, "policy": {}}
    assert call(client, "check", request).status_code == 422
    request["confirmation"] = frame["alignment_id"]
    result = call(client, "check", request)
    result.raise_for_status()
    row = result.json()["report"]["results"][0]
    assert row["reference"] == source["elements"][0]["source"]
    assert row["evidence"]["common_m3"] == pytest.approx(0.016)
    decision = {"pair_id": row["pair_id"], "action": "accept", "reviewer": "MEP", "note": "RFI-1"}
    saved = call(client, "decide", decision, result.content)
    saved.raise_for_status()
    assert saved.json()["history"] == [decision]
    assert saved.json()["report"]["violation_count"] == 1
    assert call(client, "resume", saved=saved.content).content == saved.content
    altered = saved.content.replace(b"RFI-1", b"RFI-2")
    assert call(client, "bcf", saved=altered).status_code == 422
    delivered = call(client, "bcf", saved=saved.content)
    delivered.raise_for_status()
    path = tmp_path / "issues.bcf"
    path.write_bytes(delivered.content)
    verify_bcf(path, Review.model_validate_json(saved.content).report)
