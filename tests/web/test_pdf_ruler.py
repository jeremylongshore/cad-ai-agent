import io
import json
from copy import deepcopy
from pathlib import Path

import pytest
from PIL import Image

from cad_dxf_agent.core.pdf_measure import LengthMeasurement, verified_measurement

SLAB = Path(__file__).parents[2] / "src/cad_dxf_agent/examples/slab/addendum.pdf"


@pytest.fixture
def drawing(client):
    uploaded = client.post(
        "/api/upload", files={"file": (SLAB.name, SLAB.read_bytes(), "application/pdf")}
    )
    assert uploaded.status_code == 200
    return uploaded.json()


def request_for(client, drawing):
    sid = drawing["session_id"]
    page = client.get("/api/pdf/page", params={"session_id": sid, "page": 2})
    assert page.status_code == 200 and page.headers["x-pdf-pages"] == "2"
    frame = json.loads(page.headers["x-pdf-frame"])
    record = {
        "frame": frame,
        "viewport": [80, 80, 320, 300],
        "reference": [[100, 94], [300, 94]],
        "distance": 40,
        "unit": "ft",
    }
    return {
        "session_id": sid,
        "frame": frame,
        "calibration_json": json.dumps({"schema_version": 1, "viewports": [record]}),
    }


def test_original_pages_and_cli_measurement(client, drawing, tmp_path):
    info = drawing["file_info"]
    assert info["pdf_page_count"] == 2 and info["pdf_first_frame"]["page"] == 1
    params = {"session_id": drawing["session_id"]}
    original = client.get("/api/render", params=params)
    first = client.get("/api/pdf/page", params={**params, "page": 1})
    assert (
        first.content == original.content
        and json.loads(first.headers["x-pdf-frame"]) == info["pdf_first_frame"]
    )
    second = client.get("/api/pdf/page", params={**params, "page": 2})
    assert second.content != first.content
    with Image.open(io.BytesIO(second.content)) as img:
        assert img.format == "PNG" and max(img.size) <= 4096
    body = request_for(client, drawing)
    result = client.post("/api/pdf/calibration", json=body)
    assert result.status_code == 200 and result.json() == json.loads(body["calibration_json"])
    length = client.post(
        "/api/pdf/length", json={**body, "line": [[100, 120], [100, 280]], "unit": "ft"}
    )
    assert length.status_code == 200 and length.json()["physical_length"] == 32
    path = tmp_path / "scale.json"
    path.write_text(body["calibration_json"])
    saved = LengthMeasurement.model_validate(length.json())
    with verified_measurement(saved, SLAB, path) as (replayed, _):
        assert replayed == saved


@pytest.mark.parametrize(
    "case",
    [
        "page_zero",
        "page_missing",
        "phantom_calibration",
        "other_page_size",
        "wrong_source",
        "stale_frame",
        "outside",
        "conflict",
        "duplicate",
        "other_user",
    ],
)
def test_unavailable_pdf_inputs_yield_no_length(client, drawing, auth_user, case):
    body = request_for(client, drawing)
    line = [[100, 120], [100, 280]]
    scale = json.loads(body["calibration_json"])
    record = scale["viewports"][0]
    if case.startswith("page_"):
        result = client.get(
            "/api/pdf/page",
            params={"session_id": body["session_id"], "page": 0 if case == "page_zero" else 3},
        )
        assert result.status_code == 422
        return
    if case == "other_user":
        auth_user["uid"] = "other-workspace"
        assert (
            client.get(
                "/api/pdf/page", params={"session_id": body["session_id"], "page": 1}
            ).status_code
            == 404
        )
        assert client.post("/api/pdf/calibration", json=body).status_code == 404
    if case == "wrong_source":
        record["frame"]["source_sha256"] = "0" * 64
    if case == "phantom_calibration":
        record["frame"]["page"] = 3
    if case == "other_page_size":
        record["frame"].update(page=1, width=record["frame"]["width"] + 1)
    if case == "stale_frame":
        body["frame"]["width"] += 1
    if case == "outside":
        line = [[1, 1], [10, 10]]
    if case == "conflict":
        inset = deepcopy(record)
        inset.update(viewport=[90, 150, 140, 200], reference=[[100, 160], [120, 160]], distance=100)
        scale["viewports"].append(inset)
    raw = json.dumps(scale)
    body["calibration_json"] = (
        raw if case != "duplicate" else raw.replace('"distance":', '"distance":5,"distance":')
    )
    if case in ("phantom_calibration", "other_page_size"):
        assert client.post("/api/pdf/calibration", json=body).status_code == 422
    result = client.post("/api/pdf/length", json={**body, "line": line, "unit": "ft"})
    assert result.status_code == (404 if case == "other_user" else 422)
    assert "physical_length" not in result.json()
