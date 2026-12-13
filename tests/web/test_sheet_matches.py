import json
from pathlib import Path

import pytest

from cad_dxf_agent.core.comparison.sheets import match_sheets
from cad_dxf_agent.core.sheet_manifest import build_manifest

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "revision"
DXF = FIXTURES / "clean" / "master.dxf"
PDF = FIXTURES / "sheet_sets" / "issued.pdf"


@pytest.mark.parametrize(
    "before, after, pair",
    [
        (PDF, FIXTURES / "sheet_sets" / "revised.pdf", ("page:2", "page:4")),
        (PDF, DXF, ("page:1", "layout:Model")),
        (DXF, DXF, ("layout:Model", "layout:Model")),
    ],
)
def test_source_pair_matches_cli_engine(client, before, after, pair):
    response = client.post(
        "/api/sheet-matches",
        files={
            "before": ("../" + before.name, before.read_bytes()),
            "after": (after.name, after.read_bytes()),
        },
        data={"pairs": json.dumps([pair])},
    )
    assert response.status_code == 200, response.text
    expected = match_sheets(build_manifest(before), build_manifest(after), [pair])
    assert response.json() == expected.model_dump(mode="json")


def test_invalid_pair_sources_and_cleanup(client, tmp_path, monkeypatch):
    from tempfile import TemporaryDirectory

    from web.backend import main, sheet_matching

    monkeypatch.setattr(
        sheet_matching,
        "TemporaryDirectory",
        lambda **kwargs: TemporaryDirectory(dir=tmp_path, **kwargs),
    )
    files = {"before": ("issued.pdf", PDF.read_bytes()), "after": ("same.pdf", PDF.read_bytes())}
    for pairs in ['{"before": 1}', '[["page:99", "page:1"]]']:
        assert (
            client.post("/api/sheet-matches", files=files, data={"pairs": pairs}).status_code == 422
        )
    for name in ["invalid.txt", "invalid.pdf"]:
        assert (
            client.post(
                "/api/sheet-matches", files={**files, "after": (name, b"broken")}
            ).status_code
            == 422
        )
    monkeypatch.setattr(main, "MAX_UPLOAD_SIZE", 20)
    assert client.post("/api/sheet-matches", files=files).status_code == 413
    assert list(tmp_path.iterdir()) == []


def test_sheet_match_requires_identity_outside_workstation(unauth_client, monkeypatch):
    monkeypatch.delenv("CAD_WEB_DEV_MODE", raising=False)
    files = {"before": ("issued.pdf", b""), "after": ("revised.pdf", b"")}
    assert unauth_client.post("/api/sheet-matches", files=files).status_code == 401


def test_reopen_sheet_report_with_renamed_sources_and_reject_changed_evidence(client):
    revision = FIXTURES / "sheet_sets" / "revised.pdf"
    files = {
        "before": (PDF.name, PDF.read_bytes()),
        "after": (revision.name, revision.read_bytes()),
    }
    endpoint = "/api/sheet-matches"
    first = client.post(endpoint, files=files, data={"pairs": '[["page:2","page:4"]]'})
    assert first.status_code == 200
    saved = {
        **files,
        "saved_report": ("../../saved.json", first.content),
        "before": ("renamed.pdf", PDF.read_bytes()),
    }
    restored = client.post(endpoint, files=saved)
    assert restored.content == first.content
    cleared = client.post(endpoint, files=saved, data={"pairs": "[]"})
    assert [entry["method"] for entry in cleared.json()["matches"]] == ["automatic"]
    invalid = first.json()
    invalid["unresolved_after"].clear()
    response = client.post(
        endpoint,
        files={**saved, "saved_report": ("edit.json", json.dumps(invalid))},
        data={"pairs": "[]"},
    )
    assert response.status_code == 422
    assert "does not reproduce" in response.json()["detail"]


def test_reviewed_pdf_labels_match_cli_and_reopen(client, tmp_path):
    from cad_dxf_agent.cli.analyze import main

    drawings = Path(__file__).resolve().parents[2] / "src/cad_dxf_agent/examples/slab"
    labels = FIXTURES.parent / "pdf_review"
    before, after = drawings / "slab.pdf", drawings / "addendum.pdf"
    uploads = [
        ("before", (before.name, before.read_bytes())),
        ("after", (after.name, after.read_bytes())),
    ]
    args = ["match-sheets", str(before), str(after)]
    for side, prefix in (("before", "issued"), ("after", "addendum")):
        for field in ("number", "title"):
            label = labels / f"{prefix}-sheet-{field}.json"
            args.extend([f"--{side}-label", str(label)])
            uploads.append((f"{side}_labels", ("label.json", label.read_bytes())))
    output = tmp_path / "cli.json"
    assert main([*args, "--output", str(output)]) == 0
    response = client.post("/api/sheet-matches", files=uploads)
    assert response.status_code == 200, response.text
    assert response.content == output.read_bytes()
    (match,) = response.json()["matches"]
    assert (match["before"], match["after"], match["evidence"]) == (
        "page:1",
        "page:2",
        ["sheet_number:s-101"],
    )
    assert match["label_changes"]["sheet_title"] == [
        "Slab plan with two openings",
        "Revised slab and openings",
    ]
    saved = [("saved_report", ("review.json", response.content))]
    assert client.post("/api/sheet-matches", files=uploads[:2] + saved).content == response.content
    conflict = client.post("/api/sheet-matches", files=uploads + saved)
    assert conflict.status_code == 422 and "own reviewed labels" in conflict.json()["detail"]

    alternate = json.loads(uploads[2][1][1])
    alternate["text"] = "S-102"
    response = client.post(
        "/api/sheet-matches",
        files=[*uploads, ("before_labels", ("label.json", json.dumps(alternate)))],
    )
    assert response.status_code == 200
    assert response.json()["matches"] == []
    assert response.json()["unresolved_before"][0]["reason"] == "conflicting_sheet_labels"


def test_reject_unusable_labels_and_bound_combined_uploads(client, monkeypatch):
    from web.backend import main

    labels = FIXTURES.parent / "pdf_review"
    wrong = (labels / "issued-sheet-number.json").read_bytes()
    sources = [
        ("before", ("issued.pdf", PDF.read_bytes())),
        ("after", ("after.dxf", DXF.read_bytes())),
    ]
    for side, content, message in (
        ("before_labels", wrong, "different source revision"),
        ("before_labels", b"{", "reviewed label JSON"),
        ("after_labels", wrong, "after PDF"),
    ):
        response = client.post(
            "/api/sheet-matches", files=[*sources, (side, ("label.json", content))]
        )
        assert response.status_code == 422 and message in response.json()["detail"]
    monkeypatch.setattr(main, "MAX_UPLOAD_SIZE", 2400)
    padded = wrong.ljust(1500)
    files = [sources[0], ("after", ("after.pdf", PDF.read_bytes()))]
    response = client.post(
        "/api/sheet-matches",
        files=[*files, ("before_labels", ("a.json", padded)), ("after_labels", ("a.json", padded))],
    )
    assert response.status_code == 413 and "combined" in response.json()["detail"]
