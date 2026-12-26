"""Verify native estimator handoffs before exposing a schedule or download."""

import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

pytest.importorskip("fastapi")
pytestmark = pytest.mark.web

PACKET = Path(__file__).parents[1] / "fixtures/revision/table_names/sender-v13.zip"


def test_received_spreadsheet_and_decisions_are_bound_to_sender(client):
    route = "/api/quantity-packets"
    payload = {"packet": ("received.zip", PACKET.read_bytes())}
    with ZipFile(PACKET) as archive:
        issued = json.loads(archive.read("review.json"))
        csv = archive.read("quantities.csv")
    assert client.post(route + "/review", files=payload).json() == issued
    response = client.post(route + "/csv", files=payload)
    assert response.status_code == 200 and response.content == csv
    without_history = {**issued, "actions": []}
    files = {**payload, "review_json": ("review.json", json.dumps(without_history))}
    for op in ("review", "csv", "packet"):
        rejected = client.post(route + "/" + op, files=files)
        assert rejected.status_code == 409 and "retain the decisions" in rejected.json()["detail"]
    bad = client.post(route + "/review", files=payload, data={"action": "{}"})
    assert bad.status_code == 422


@pytest.mark.parametrize(
    ("member", "detail"),
    [("quantities.csv", "quantities.csv differs"), ("after.dxf", "source hash differs")],
)
def test_received_packet_checks_csv_and_original_bytes(client, member, detail):
    raw = io.BytesIO()
    with ZipFile(PACKET) as source, ZipFile(raw, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            target.writestr(name, data + b"changed" if name == member else data)
    res = client.post(
        "/api/quantity-packets/csv", files={"packet": ("changed.zip", raw.getvalue())}
    )
    assert res.status_code == 422
    assert detail in res.json()["detail"]


def test_review_rejects_altered_highlight_before_returning_data(client, tmp_path):
    from cad_dxf_agent.cli.packet import publish_packet

    issued = client.post(
        "/api/quantity-packets/packet?with_manifest=true",
        files={"packet": ("sender.zip", PACKET.read_bytes())},
    )
    assert issued.status_code == 200
    with ZipFile(io.BytesIO(issued.content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    assert "manifest.json" in files
    files["changes.pdf"] += b"altered"
    altered = tmp_path / "altered.zip"
    publish_packet(altered, files)
    response = client.post(
        "/api/quantity-packets/review", files={"packet": ("altered.zip", altered.read_bytes())}
    )
    assert response.status_code == 422
    assert "manifest" in response.json()["detail"]


def test_required_evidence_member_size_limit(client, monkeypatch):
    from web.backend import quantity_packets

    monkeypatch.setattr(quantity_packets, "MAX_UPLOAD_SIZE", 1024)
    response = client.post(
        "/api/quantity-packets/review", files={"packet": ("sender.zip", PACKET.read_bytes())}
    )
    assert response.status_code == 422 and "1024-byte limit" in response.json()["detail"]
