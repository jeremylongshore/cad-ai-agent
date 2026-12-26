import io
import json
from contextlib import closing
from copy import deepcopy
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from cad_dxf_agent.core.pdf_measure import (
    AreaMeasurement,
    LengthMeasurement,
    PathMeasurement,
    verified_measurement,
)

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


def test_pdf_area_uses_issued_source_scale_and_openings(client, tmp_path):
    source = SLAB.with_name("slab.pdf")
    response = client.post(
        "/api/upload", files={"file": (source.name, source.read_bytes(), "application/pdf")}
    )
    drawing = response.json()
    frame = drawing["file_info"]["pdf_first_frame"]
    calibration = {
        "schema_version": 1,
        "viewports": [
            {
                "frame": frame,
                "viewport": [50, 80, 520, 440],
                "reference": [[100, 94], [500, 94]],
                "distance": 40,
                "unit": "ft",
            }
        ],
    }
    body = {
        "session_id": drawing["session_id"],
        "frame": frame,
        "calibration_json": json.dumps(calibration),
        "unit": "ft",
        "vertices": [[100, 120], [500, 120], [500, 420], [100, 420]],
    }
    gross = client.post("/api/pdf/area", json=body)
    assert gross.status_code == 200 and gross.json()["physical_area"] == 1200
    body["openings"] = [
        [[170, 180], [230, 180], [230, 280], [170, 280]],
        [[385, 295], [425, 295], [425, 345], [385, 345]],
    ]
    response = client.post("/api/pdf/area", json=body)
    assert response.status_code == 200
    area = AreaMeasurement.model_validate(response.json())
    assert (area.physical_area, area.gross_area, area.deducted_area, area.unit) == (
        1120,
        1200,
        80,
        "ft2",
    )
    assert [opening.physical_area for opening in area.openings] == [60, 20]
    path = tmp_path / "scale.json"
    path.write_text(body["calibration_json"])
    with verified_measurement(area, source, path) as (replayed, _):
        assert replayed == area


@pytest.mark.parametrize("case", ["bowtie", "touch", "overlap", "conflict", "source", "owner"])
def test_invalid_pdf_area_returns_no_quantity(client, drawing, auth_user, case):
    body = request_for(client, drawing)
    ring = [[100, 120], [300, 120], [300, 280], [100, 280]]
    opening = [[150, 145], [180, 145], [180, 180], [150, 180]]
    openings = [opening]
    calibration = json.loads(body["calibration_json"])
    record = calibration["viewports"][0]
    if case == "bowtie":
        ring[1], ring[2] = ring[2], ring[1]
    elif case == "touch":
        opening[0][0] = 100
    elif case == "overlap":
        openings.append(opening)
    elif case == "conflict":
        inset = deepcopy(record)
        inset.update(viewport=[190, 190, 230, 230], reference=[[195, 200], [215, 200]], distance=30)
        calibration["viewports"].append(inset)
    elif case == "source":
        record["frame"]["source_sha256"] = "0" * 64
    else:
        auth_user["uid"] = "other-workspace"
    body.update(
        vertices=ring, openings=openings, unit="ft", calibration_json=json.dumps(calibration)
    )
    result = client.post("/api/pdf/area", json=body)
    assert result.status_code == (404 if case == "owner" else 422)
    assert "physical_area" not in result.json()


def test_pdf_path_replays_all_legs_in_selected_units(client, drawing, tmp_path):
    body = request_for(client, drawing)
    vertices = [[100, 120], [300, 120], [300, 280]]
    result = client.post("/api/pdf/path", json={**body, "vertices": vertices, "unit": "m"})
    assert result.status_code == 200
    saved = PathMeasurement.model_validate(result.json())
    assert saved.segment_lengths == pytest.approx([12.192, 9.7536])
    assert saved.physical_length == pytest.approx(21.9456)
    assert saved.unit == "m"
    calibration = tmp_path / "calibration.json"
    calibration.write_text(body["calibration_json"])
    with verified_measurement(saved, SLAB, calibration) as (replayed, _):
        assert saved == replayed
    retraced = client.post(
        "/api/pdf/path", json={**body, "vertices": [*vertices, vertices[1]], "unit": "ft"}
    )
    assert retraced.status_code == 200
    assert retraced.json()["segment_lengths"] == [40, 32, 32]
    assert retraced.json()["physical_length"] == 104


@pytest.mark.parametrize(
    "case", ["one_point", "duplicate", "outside", "conflict", "source", "owner"]
)
def test_invalid_pdf_path_has_no_length(client, drawing, auth_user, case):
    body = request_for(client, drawing)
    vertices = [[100, 120], [300, 120], [300, 280]]
    calibration = json.loads(body["calibration_json"])
    record = calibration["viewports"][0]
    if case == "one_point":
        vertices = vertices[:1]
    elif case == "duplicate":
        vertices.append(vertices[-1])
    elif case == "outside":
        vertices[1] = [330, 120]
    elif case == "conflict":
        inset = deepcopy(record)
        inset.update(viewport=[180, 100, 210, 150], reference=[[185, 110], [205, 110]], distance=30)
        calibration["viewports"].append(inset)
    elif case == "source":
        record["frame"]["source_sha256"] = "0" * 64
    else:
        auth_user["uid"] = "other-workspace"
    result = client.post(
        "/api/pdf/path",
        json={
            **body,
            "vertices": vertices,
            "unit": "ft",
            "calibration_json": json.dumps(calibration),
        },
    )
    assert result.status_code == (404 if case == "owner" else 422)
    assert "segment_lengths" not in result.json()


REVIEW_FILES = Path(__file__).parents[1] / "fixtures/pdf_review"


def saved_review_body(drawing, kind="length"):
    return {
        "session_id": drawing["session_id"],
        "calibration_json": (REVIEW_FILES / "calibration.json").read_text(),
        "measurement_json": (REVIEW_FILES / f"{kind}.json").read_text(),
    }


@pytest.mark.parametrize("kind", ["length", "route", "area", "legacy"])
def test_workstation_reopens_cli_evidence(client, drawing, kind):
    body = saved_review_body(drawing, "area" if kind == "legacy" else kind)
    saved = json.loads(body["measurement_json"])
    if kind == "legacy":
        saved["physical_area"] = saved.pop("gross_area")
        del saved["deducted_area"], saved["openings"]
        body["measurement_json"] = json.dumps(saved)
    response = client.post("/api/pdf/review", json=body)
    assert response.status_code == 200
    actual = response.json()
    assert {key: actual[key] for key in saved} == saved
    if kind == "legacy":
        assert actual["openings"] == [] and actual["deducted_area"] == 0
        assert actual["gross_area"] == saved["physical_area"]


def test_marked_pdf_includes_review_and_detail_of_the_original(client, drawing):
    body = saved_review_body(drawing)
    response = client.post("/api/pdf/review?marked=true", json=body)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    digest = json.loads(body["measurement_json"])["frame"]["source_sha256"]
    with pdfium.PdfDocument(response.content) as document:
        assert len(document) == 2
        for number, title in enumerate(["Measurement review", "Trace detail"]):
            with closing(document[number]) as page, closing(page.get_textpage()) as text_page:
                text = text_page.get_text_bounded()
                for expected in (title, "32 ft", SLAB.name, "Page 2", digest):
                    assert expected in text


@pytest.mark.parametrize(
    "case", ["total", "legs", "deduction", "source", "page", "scale", "duplicate", "owner"]
)
def test_invalid_saved_measurement_cannot_create_a_marked_review(client, drawing, auth_user, case):
    kind = {"legs": "route", "deduction": "area"}.get(case, "length")
    body = saved_review_body(drawing, kind)
    saved = json.loads(body["measurement_json"])
    if case == "total":
        saved["physical_length"] += 1
    elif case == "legs":
        saved["segment_lengths"].reverse()
    elif case == "deduction":
        saved["openings"][0]["physical_area"] += 1
    elif case == "source":
        saved["frame"]["source_sha256"] = "0" * 64
    elif case == "page":
        saved["frame"]["page"] = 1
    elif case == "scale":
        scale = json.loads(body["calibration_json"])
        scale["viewports"][0]["distance"] += 10
        body["calibration_json"] = json.dumps(scale)
    elif case == "owner":
        auth_user["uid"] = "other-estimator"
    body["measurement_json"] = json.dumps(saved)
    if case == "duplicate":
        body["measurement_json"] = body["measurement_json"].replace(
            '"physical_length":', '"physical_length": 1, "physical_length":'
        )
    for marked in ("false", "true"):
        response = client.post(f"/api/pdf/review?marked={marked}", json=body)
        assert response.status_code == (404 if case == "owner" else 422)
        assert response.headers["content-type"] == "application/json"
        assert "frame" not in response.json()


def test_review_printed_label_from_original_page(client, drawing, auth_user, monkeypatch):
    from web.backend import pdf_workstation

    from cad_dxf_agent.models.pdf_page import ReviewedLabel

    original = json.loads(
        (Path(__file__).parents[1] / "fixtures/pdf_review/addendum-sheet-number.json").read_text()
    )
    body = {
        "session_id": drawing["session_id"],
        **{key: original[key] for key in ("frame", "region", "field")},
    }

    def recognize(crop):
        with Image.open(io.BytesIO(crop)) as image:
            assert image.size == (116, 52)
        return "S-1O1"

    monkeypatch.setattr(pdf_workstation, "recognize_label", recognize)
    suggestion = client.post("/api/pdf/label", json=body)
    assert suggestion.status_code == 200
    assert suggestion.json()["text"] == "S-1O1" and suggestion.json()["status"] == "suggested"

    def unavailable(_):
        raise ValueError("OCR unavailable")

    monkeypatch.setattr(pdf_workstation, "recognize_label", unavailable)
    assert client.post("/api/pdf/label", json=body).status_code == 422
    confirmed = {**body, "confirmed_text": "  S-101 "}
    reviewed = client.post("/api/pdf/label", json=confirmed)
    assert reviewed.status_code == 200 and reviewed.json() == original
    assert ReviewedLabel.model_validate(reviewed.json()).field == "sheet_number"
    for overrides in (
        {"frame": {**body["frame"], "source_sha256": "0" * 64}},
        {"frame": {**body["frame"], "width": 601}},
        {"frame": {**body["frame"], "page": 3}},
        {"region": [50, 50, 50, 60]},
        {"region": [-1, 20, 30, 40]},
        {"confirmed_text": "  "},
    ):
        assert client.post("/api/pdf/label", json={**confirmed, **overrides}).status_code == 422
    auth_user["uid"] = "other-reviewer"
    assert client.post("/api/pdf/label", json=confirmed).status_code == 404


def test_measurement_checks_other_calibrated_pages_in_both_clients(
    client, drawing, tmp_path, capsys
):
    from cad_dxf_agent.cli.analyze import main

    body = request_for(client, drawing)
    scale = json.loads(body["calibration_json"])
    extra = deepcopy(scale["viewports"][0])
    extra["frame"]["page"] = 3
    scale["viewports"].append(extra)
    body["calibration_json"] = json.dumps(scale)
    result = client.post(
        "/api/pdf/length", json={**body, "line": [[100, 120], [100, 280]], "unit": "ft"}
    )
    assert result.status_code == 422
    assert result.json()["detail"] == "A calibrated page does not exist in this source PDF."
    path = tmp_path / "scale.json"
    path.write_text(body["calibration_json"])
    assert (
        main(
            [
                "measure-pdf",
                str(SLAB),
                "--page",
                "2",
                "--calibration",
                str(path),
                "--unit",
                "ft",
                "--line",
                "100",
                "120",
                "100",
                "280",
            ]
        )
        == 2
    )
    assert result.json()["detail"] in capsys.readouterr().err


def test_calibration_text_never_opens_a_local_file(client, drawing, tmp_path, monkeypatch):
    """A valid calibration outside the session is data only when posted as JSON."""
    body = request_for(client, drawing)
    review = saved_review_body(drawing)
    evidence = tmp_path / "private calibration.json"
    evidence.write_text(review["calibration_json"], encoding="utf-8")
    alias = tmp_path / "scale.json"
    alias.symlink_to(evidence)
    monkeypatch.chdir(tmp_path)
    opened = []
    original = Path.open

    def record_open(self, *args, **kwargs):
        if self.name in (alias.name, evidence.name):
            opened.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", record_open)
    line = [[100, 120], [100, 280]]
    requests = {
        "calibration": body,
        "length": dict(body, line=line, unit="ft"),
        "path": dict(body, vertices=line, unit="ft"),
        "area": dict(body, vertices=[*line, [180, 120]], unit="ft"),
        "review": review,
    }
    for route, payload in requests.items():
        url = f"/api/pdf/{route}"
        for filename in (str(evidence), evidence.name, str(alias), json.dumps(str(evidence))):
            result = client.post(url, json=dict(payload, calibration_json=filename))
            assert result.status_code == 422
            assert evidence.name not in result.text and str(tmp_path) not in result.text
        assert client.post(url, json=payload).status_code == 200
    assert opened == []

    # Control for the witness and the deliberate local replay path.
    saved = LengthMeasurement.model_validate_json(review["measurement_json"])
    with verified_measurement(saved, SLAB, evidence) as (actual, _):
        assert actual == saved
    assert opened == [evidence]


def test_calibration_limit_counts_utf8_bytes_for_both_inputs(
    client, drawing, tmp_path, monkeypatch
):
    from cad_dxf_agent.core import review_measure
    from cad_dxf_agent.core.pdf_measure import open_pdf_page
    from cad_dxf_agent.core.review import ReviewError

    body = request_for(client, drawing)
    raw = body["calibration_json"]
    monkeypatch.setattr(review_measure, "MAX_EVIDENCE", len(raw.encode()))
    assert client.post("/api/pdf/calibration", json=body).status_code == 200
    local = tmp_path / "scale.json"
    with open_pdf_page(SLAB, 2) as (frame, page):
        local.write_bytes(raw.encode())
        valid = review_measure.document_calibration(local, frame, page)
        assert valid == review_measure.document_calibration_json(raw, frame, page)
        for invalid in (raw + " ", raw[:-1] + "é"):
            local.write_bytes(invalid.encode())
            with pytest.raises(ReviewError, match="exceeds the evidence limit"):
                review_measure.document_calibration(local, frame, page)
            result = client.post("/api/pdf/calibration", json=dict(body, calibration_json=invalid))
            assert (
                result.status_code == 422
                and "exceeds the evidence limit" in result.json()["detail"]
            )
