"""Only the owner can inspect the active revision of a drawing."""

from hashlib import sha256
from pathlib import Path

import pytest

SHEET = Path(__file__).parents[1] / "fixtures/revision/title_blocks/sheets.dxf"
URL = "/api/revision-table"


@pytest.fixture
def opened_sheet(client):
    response = client.post(
        "/api/upload",
        files={"file": ("sheets.dxf", SHEET.read_bytes(), "application/octet-stream")},
    )
    assert response.status_code == 200
    return {"session_id": response.json()["session_id"]}


def test_inventory_requires_authentication(unauth_client):
    assert unauth_client.post(URL, json={"session_id": "missing"}).status_code == 401


def test_inventory_hides_another_users_session(client, opened_sheet, auth_user, monkeypatch):
    monkeypatch.setitem(auth_user, "uid", "different-user")
    assert client.post(URL, json=opened_sheet).status_code == 404


def test_preview_tracks_working_dxf_without_edits(client, opened_sheet, auth_user, tmp_path):
    from web.backend.main import session_mgr

    session = session_mgr.get(opened_sheet["session_id"], auth_user["uid"])
    original = session.original_path.read_bytes()
    working = session.working_path
    assert working.read_bytes() == original
    inventory = client.post(URL, json=opened_sheet).json()
    assert inventory["source_sha256"] == sha256(original).hexdigest()
    table = next(t for t in inventory["tables"] if t["target"] == "5C")
    selection = {
        "layout": "A-102",
        "target": "5C",
        "rows": table["suggested_rows"],
        "entry": {"revision": "C", "date": "2026-12-25", "description": "Pipe", "initials": "KP"},
    }
    payload = {**opened_sheet, "selection": selection}
    assert client.post(URL, json=payload).status_code == 422
    payload["source_sha256"] = inventory["source_sha256"]
    result = client.post(URL, json=payload).json()
    assert result["destination"] == 3
    assert session.working_path == working and working.read_bytes() == original
    selection["entry"]["revision"] = "B"
    refusal = client.post(URL, json=payload).json()
    assert refusal["destination"] is None
    assert "Duplicate revision" in refusal["problems"][0]
    changed = SHEET.with_name("unsupported.dxf").read_bytes()
    session.working_path = tmp_path / "active.dxf"
    session.working_path.write_bytes(changed)
    assert client.post(URL, json=payload).status_code == 409
    refreshed = client.post(URL, json=opened_sheet).json()
    assert refreshed["source_sha256"] == sha256(changed).hexdigest()
    assert {t["kind"] for t in refreshed["tables"]} == {"external", "native"}
    assert session.original_path.read_bytes() == original == SHEET.read_bytes()
    assert session.working_path.read_bytes() == changed
