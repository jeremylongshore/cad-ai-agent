import hashlib
import json
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.pdf_markups import read_page_markups

SOURCE = Path(__file__).parents[1] / "fixtures/test_pdfs/marked-pump-room.pdf"


@pytest.mark.parametrize(
    ("angle", "region"),
    [
        (0, (40, 110, 80, 150)),
        (90, (40, 40, 80, 80)),
        (180, (200, 40, 240, 80)),
        (270, (110, 200, 150, 240)),
    ],
)
def test_region_follows_cropped_page_rotation(tmp_path, angle, region):
    source = tmp_path / "rotated.pdf"
    with closing(pdfium.PdfDocument(SOURCE)) as doc:
        with closing(doc[1]) as page:
            page.set_rotation(angle)
        doc.save(source)
    report = read_page_markups(source, 2)
    assert report.markups[0].region == region
    assert report.frame.source_sha256 == hashlib.sha256(source.read_bytes()).hexdigest()
    assert report.markups[-1].region is None


def test_markup_cli_and_session_agree(client, auth_user, capsys):
    uploaded = client.post(
        "/api/upload", files={"file": (SOURCE.name, SOURCE.read_bytes(), "application/pdf")}
    )
    params = {"session_id": uploaded.json()["session_id"], "page": 2}
    result = client.get("/api/pdf/markups", params=params)
    assert result.status_code == 200
    assert main(["pdf-markups", str(SOURCE), "--page", "2"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == result.json()
    page = client.get("/api/pdf/page", params=params)
    assert report["frame"] == json.loads(page.headers["x-pdf-frame"])
    marks = report["markups"]
    assert [m["slot"] for m in marks] == [1, 3, 6]
    assert marks[0]["author"] == "Estimator"
    assert marks[1]["contents"] == "Vérifier Ø80" and marks[1]["region"] == [0, 0, 20, 20]
    assert client.get("/api/pdf/markups", params={**params, "page": 3}).status_code == 422
    assert main(["pdf-markups", str(SOURCE), "--page", "3"]) == 2
    assert not capsys.readouterr().out
    auth_user["uid"] = "another-reviewer"
    assert client.get("/api/pdf/markups", params=params).status_code == 404
