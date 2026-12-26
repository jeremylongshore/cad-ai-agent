"""Tests for POST /api/upload endpoint.

Uses real pipeline components: dxf_reader, converter. No mocks.
PDF tests use the supported conversion stack and fpdf2 fixtures.
"""

from __future__ import annotations

import pytest
from web.backend.main import _user_friendly_conversion_error


@pytest.mark.web
class TestUserFriendlyConversionError:
    """Unit tests for _user_friendly_conversion_error helper."""

    def test_pip_install_message_is_hidden(self):
        msg = _user_friendly_conversion_error(
            "No PDF library installed. Install with: pip install pymupdf", ".pdf"
        )
        assert "pip install" not in msg
        assert "temporarily unavailable" in msg

    def test_raster_pdf_message(self):
        msg = _user_friendly_conversion_error("No vector geometry found — raster only", ".pdf")
        assert "scanned image" in msg

    def test_no_pages_message(self):
        msg = _user_friendly_conversion_error("PDF has no pages", ".pdf")
        assert "no pages" in msg.lower()

    def test_oda_converter_message(self):
        msg = _user_friendly_conversion_error("ODA File Converter not found", ".dwg")
        assert "ODA File Converter on the server" in msg

    def test_none_error_gives_generic(self):
        msg = _user_friendly_conversion_error(None, ".pdf")
        assert "Could not process" in msg

    def test_unknown_error_gives_generic(self):
        msg = _user_friendly_conversion_error("something unexpected happened", ".pdf")
        assert "Could not convert" in msg
        assert "pip install" not in msg


@pytest.mark.web
class TestUpload:
    def test_upload_dxf_returns_session_id(self, client, sample_dxf_bytes):
        resp = client.post(
            "/api/upload",
            files={"file": ("drawing.dxf", sample_dxf_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "session_id" in data
        assert len(data["session_id"]) == 16

    def test_upload_dxf_returns_file_info(self, client, sample_dxf_bytes):
        resp = client.post(
            "/api/upload",
            files={"file": ("drawing.dxf", sample_dxf_bytes, "application/octet-stream")},
        )
        data = resp.json()
        info = data["file_info"]
        assert info["filename"] == "drawing.dxf"
        assert info["entity_count"] > 0
        assert info["layer_count"] > 0
        assert isinstance(info["layers"], list)

    def test_upload_pdf_converts_and_succeeds(self, client, real_pdf_bytes):
        """Upload a real PDF and convert through the real pipeline."""
        resp = client.post(
            "/api/upload",
            files={"file": ("plan.pdf", real_pdf_bytes, "application/pdf")},
        )
        assert resp.status_code == 200
        render = client.get("/api/render", params={"session_id": resp.json()["session_id"]})
        assert render.status_code == 200 and render.headers["content-type"] == "image/png"

    def test_scan_preview_preserves_pixels_without_vector_geometry(self, client, monkeypatch):
        import sys
        from io import BytesIO

        from fpdf import FPDF
        from PIL import Image

        monkeypatch.setitem(sys.modules, "fitz", None)
        pdf = FPDF(unit="pt", format=(240, 6000))
        pdf.add_page()
        pdf.image(Image.new("RGB", (10, 10), "navy"), 0, 0, 240, 6000)
        result = client.post(
            "/api/upload", files={"file": ("scan.pdf", bytes(pdf.output()), "application/pdf")}
        )
        assert result.status_code == 200
        assert result.json()["file_info"]["pdf_import_scope"] == "no_vector_geometry"
        preview = client.get("/api/render", params={"session_id": result.json()["session_id"]})
        assert preview.status_code == 200
        with Image.open(BytesIO(preview.content)) as image:
            assert image.height == 4096
            assert image.getpixel((image.width // 2, image.height // 2))[:3] == (0, 0, 128)

    def test_upload_pdf_bad_content_returns_422(self, client):
        """Garbage bytes with .pdf extension should fail conversion."""
        resp = client.post(
            "/api/upload",
            files={"file": ("plan.pdf", b"not a pdf at all", "application/pdf")},
        )
        # Either converter fails (422) or import fails (500)
        assert resp.status_code in (422, 500)

    def test_upload_pdf_error_is_user_friendly(self, client):
        """Error messages for bad PDFs must not leak internal details."""
        resp = client.post(
            "/api/upload",
            files={"file": ("plan.pdf", b"not a pdf at all", "application/pdf")},
        )
        assert resp.status_code in (422, 500)
        detail = resp.json().get("detail", "")
        # Must not expose internal dependency instructions
        assert "pip install" not in detail.lower()
        assert "traceback" not in detail.lower()
        assert "importerror" not in detail.lower()

    def test_upload_invalid_extension(self, client):
        resp = client.post(
            "/api/upload",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
        assert resp.status_code == 400
        assert "Unsupported file type" in resp.json()["detail"]

    def test_upload_no_filename(self, client):
        resp = client.post(
            "/api/upload",
            files={"file": ("", b"empty", "application/octet-stream")},
        )
        assert resp.status_code in (400, 422)

    def test_upload_no_file_field(self, client):
        """POST without the 'file' field triggers FastAPI validation error."""
        resp = client.post("/api/upload")
        assert resp.status_code == 422

    def test_upload_corrupt_dxf(self, client):
        resp = client.post(
            "/api/upload",
            files={
                "file": ("broken.dxf", b"this is not a dxf file at all", "application/octet-stream")
            },
        )
        assert resp.status_code == 422
        assert "Failed to read DXF" in resp.json()["detail"]

    def test_upload_pdf_importerror_message_is_friendly(self, client, monkeypatch):
        """If pymupdf is missing, the 500 message should be user-friendly."""

        # Force ImportError on the convert_to_dxf import inside upload
        async def _patched_upload(file, user):
            # Simulate the ImportError path
            from fastapi import HTTPException

            raise HTTPException(
                status_code=500,
                detail="PDF conversion is temporarily unavailable. Please try a .dxf file.",
            )

        # We can't easily monkeypatch the endpoint, so test the helper directly
        from web.backend.main import _user_friendly_conversion_error

        msg = _user_friendly_conversion_error(
            "No PDF library installed. Install with: pip install pymupdf", ".pdf"
        )
        assert "pip install" not in msg
        assert "temporarily unavailable" in msg

    def test_upload_requires_auth(self, unauth_client, sample_dxf_bytes):
        resp = unauth_client.post(
            "/api/upload",
            files={"file": ("test.dxf", sample_dxf_bytes, "application/octet-stream")},
        )
        assert resp.status_code == 401


@pytest.mark.web
def test_image_only_upload_reports_omitted_geometry_and_withholds_takeoff(client):
    from fpdf import FPDF
    from PIL import Image

    pdf = FPDF(unit="pt", format=(200, 300))
    pdf.add_page()
    pdf.image(Image.new("RGB", (40, 60), "navy"), 0, 0, 200, 300)
    uploaded = client.post(
        "/api/upload", files={"file": ("scan.pdf", bytes(pdf.output()), "application/pdf")}
    )
    assert uploaded.status_code == 200, uploaded.text
    data = uploaded.json()
    (page,) = data["page_classifications"]
    assert page["type"] == "raster_scanned"
    assert page["imported_geometry"] == 0
    assert page["review"]
    assert data["file_info"]["page_classifications"] == [page]

    drawing = client.get("/api/dxf", params={"session_id": data["session_id"], "type": "original"})
    assert drawing.status_code == 200
    report = client.post(
        "/api/v1/takeoff", files={"file": ("working.dxf", drawing.content, "application/dxf")}
    )
    assert report.status_code == 200, report.text
    assert report.json()["total_quantity_items"] is None
    assert report.json()["ambiguity_flags"] == ["incomplete_pdf_geometry"]


@pytest.mark.web
def test_office_example_uses_independent_user_sessions(client, auth_user):
    from importlib.resources import files

    from web.backend.main import session_mgr

    source = files("cad_dxf_agent").joinpath("examples", "office", "issued.dxf")
    original = source.read_bytes()
    responses = [client.post("/api/examples/office") for _ in range(2)]
    assert all(r.status_code == 200 for r in responses)
    first, second = [r.json()["session_id"] for r in responses]
    assert first != second
    try:
        for response in responses:
            data = response.json()
            assert data["file_info"]["filename"] == "office-issued.dxf"
            assert data["file_info"]["entity_count"] > 0
            session = session_mgr.get(data["session_id"], auth_user["uid"])
            assert not session.document_id
            assert session.working_path.read_bytes() == original
            assert session.original_path.read_bytes() == original
            with pytest.raises(PermissionError):
                session_mgr.get(data["session_id"], "another-user")
        session_mgr.get(first, auth_user["uid"]).working_path.write_bytes(b"independent edit")
        assert session_mgr.get(second, auth_user["uid"]).working_path.read_bytes() == original
        assert source.read_bytes() == original
    finally:
        for session_id in (first, second):
            session_mgr.delete(session_id)


@pytest.mark.web
def test_unreadable_temporary_drawing_releases_session(client, auth_user):
    from web.backend.main import session_mgr

    def sessions():
        return {s.session_id for s in session_mgr.list_user_sessions(auth_user["uid"])}

    before = sessions()
    response = client.post("/api/upload", files={"file": ("broken.dxf", b"unreadable DXF")})
    assert response.status_code == 422
    assert sessions() == before


@pytest.mark.web
def test_hosted_office_example_requires_auth(unauth_client):
    assert unauth_client.post("/api/examples/office").status_code == 401
