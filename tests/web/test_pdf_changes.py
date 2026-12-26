import csv
import io
import json
from pathlib import Path

import pytest
from web.backend import main

REPO = Path(__file__).parents[2]
SLAB = REPO / "src/cad_dxf_agent/examples/slab"
RECORDS = REPO / "tests/fixtures/pdf_review"
OPTIONS = {"scope": "Level 01 slab", "unit": "ft"}


def inputs():
    files = {}
    for key, path in {
        "before": SLAB / "slab.pdf",
        "after": SLAB / "addendum.pdf",
        "before_calibration": RECORDS / "issued-calibration.json",
        "after_calibration": RECORDS / "calibration.json",
        "before_measurement": RECORDS / "issued-area.json",
        "after_measurement": RECORDS / "area.json",
    }.items():
        files[key] = (
            path.name,
            path.read_bytes(),
            "application/pdf" if key in ("before", "after") else "application/json",
        )
    return files


def test_compare_and_reopen_from_both_originals(client):
    files = inputs()
    response = client.post(
        "/api/pdf/changes", files=files, data={**OPTIONS, "scope": "=Level 01 slab"}
    )
    assert response.status_code == 200
    result = response.json()
    change = json.loads(result["change_json"])
    assert (
        change["before_quantity"],
        change["after_quantity"],
        change["delta"],
        change["unit"],
    ) == ("1120.00", "1180.00", "60.00", "ft2")
    (row,) = csv.DictReader(io.StringIO(result["csv"]))
    assert (
        row["Scope"],
        row["Before PDF"],
        row["Before page"],
        row["After PDF"],
        row["After page"],
    ) == ("'=Level 01 slab", "slab.pdf", "1", "addendum.pdf", "2")
    assert row["After SHA-256"] == change["after"]["frame"]["source_sha256"]
    del files["before_measurement"], files["after_measurement"]
    files["saved_change"] = ("saved.json", result["change_json"])
    reopened = client.post("/api/pdf/changes", files=files)
    assert reopened.status_code == 200 and reopened.json() == result
    change["delta"] = "600.00"
    files["saved_change"] = ("saved.json", json.dumps(change))
    altered = client.post("/api/pdf/changes", files=files)
    assert altered.status_code == 422 and "differs" in altered.json()["detail"]
    rejected = client.post("/api/pdf/changes/packet", files=files)
    assert rejected.status_code == 422 and "differs" in rejected.json()["detail"]
    assert "content-disposition" not in rejected.headers


@pytest.mark.parametrize(
    "case", ["wrong_source", "conflict", "mixed", "missing", "extension", "mode", "oversize"]
)
def test_unverified_comparison_returns_no_downloads(client, monkeypatch, case):
    files = inputs()
    if case == "wrong_source":
        files["before"] = files["after"]
    elif case == "conflict":
        scale = json.loads(files["before_calibration"][1])
        conflicting = dict(scale["viewports"][0], distance=80)
        scale["viewports"].append(conflicting)
        files["before_calibration"] = ("conflict.json", json.dumps(scale))
    elif case == "mixed":
        files["after_measurement"] = ("length.json", (RECORDS / "length.json").read_bytes())
    elif case == "extension":
        files["before"] = ("geometry.dxf", files["before"][1])
    elif case == "missing":
        del files["before_measurement"]
    elif case == "mode":
        files["saved_change"] = ("saved.json", "{}")
    else:
        monkeypatch.setattr(main, "MAX_UPLOAD_SIZE", 64)
    response = client.post("/api/pdf/changes", files=files, data=OPTIONS)
    assert response.status_code == (413 if case == "oversize" else 422)
    assert set(response.json()) == {"detail"}
