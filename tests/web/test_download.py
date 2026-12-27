"""Tests for GET /api/download endpoint."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest


@pytest.mark.web
class TestDownload:
    @pytest.fixture
    def applied_session(self, client, upload_dxf):
        """Upload -> plan -> apply, return session_id."""
        session_id, _ = upload_dxf
        client.post(
            "/api/plan",
            json={"session_id": session_id, "prompt": "move the first line east 24 units"},
        )
        client.post("/api/apply", json={"session_id": session_id})
        return session_id

    def test_download_edited_dxf(self, client, applied_session):
        resp = client.get(f"/api/download?session_id={applied_session}")
        assert resp.status_code == 200
        assert "application/dxf" in resp.headers.get("content-type", "")

    def test_download_filename(self, client, applied_session):
        resp = client.get(f"/api/download?session_id={applied_session}")
        disposition = resp.headers.get("content-disposition", "")
        assert "test_edited.dxf" in disposition

    def test_dwg_retry_uses_new_output_and_keeps_edited_dxf(
        self, client, applied_session, monkeypatch
    ):
        from ezdxf.addons import odafc

        params = {"session_id": applied_session, "format": "dwg"}
        before = client.get("/api/download", params={"session_id": applied_session}).content
        destinations = []

        def export(doc, filename):
            assert list(doc.modelspace())
            path = Path(filename)
            destinations.append(path)
            with path.open("xb") as f:
                f.write(f"adapter output {len(destinations)}".encode())
            if len(destinations) == 2:
                raise OSError("interrupted conversion")

        monkeypatch.setattr(odafc, "export_dwg", export)
        first = client.get("/api/download", params=params)
        assert first.status_code == 200 and first.content == b"adapter output 1"
        assert "test_edited.dwg" in first.headers["content-disposition"]
        interrupted = client.get("/api/download", params=params)
        assert interrupted.status_code == 422
        assert client.get("/api/download", params=params).content == b"adapter output 3"
        assert len({path.parent for path in destinations}) == 3
        assert all(not path.parent.exists() for path in destinations)
        assert client.get("/api/download", params={"session_id": applied_session}).content == before

    def test_download_no_edited_file(self, client, upload_dxf):
        """Download without applying first."""
        session_id, _ = upload_dxf
        resp = client.get(f"/api/download?session_id={session_id}")
        assert resp.status_code == 404
        assert "No edited file" in resp.json()["detail"]

    def test_queued_dwg_keeps_its_revision_while_work_continues(
        self, client, applied_session, monkeypatch
    ):
        from ezdxf.addons import odafc
        from web.backend.main import app

        started, release = Event(), Event()
        params = {"session_id": applied_session}
        dwg_params = {**params, "format": "dwg"}
        expected = client.get("/api/download", params=params).content

        def held_export(doc, filename):
            if not started.is_set():
                started.set()
                assert release.wait(20)
            lines = [(e.dxf.handle, e.dxf.start, e.dxf.end) for e in doc.modelspace().query("LINE")]
            Path(filename).write_text(repr(lines))

        async def wait_for_queue():
            async with asyncio.timeout(5):
                while not app.state.dwg_capacity.statistics().tasks_waiting:
                    await asyncio.sleep(0.01)

        monkeypatch.setattr(odafc, "export_dwg", held_export)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(client.get, "/api/download", params=dwg_params)
            try:
                assert started.wait(5)
                dxf = pool.submit(client.get, "/api/download", params=params).result(timeout=5)
                assert dxf.status_code == 200 and dxf.content == expected
                queued = pool.submit(client.get, "/api/download", params=dwg_params)
                client.portal.call(wait_for_queue)
                for prompt in ("delete the first line", "move the first line east"):
                    client.post("/api/plan", json={**params, "prompt": prompt}).raise_for_status()
                    client.post("/api/apply", json=params).raise_for_status()
                assert not first.done() and not queued.done()
            finally:
                release.set()
            original = first.result(timeout=5)
            delivered = queued.result(timeout=5)
            latest = client.get("/api/download", params=dwg_params)
            assert original.status_code == delivered.status_code == latest.status_code == 200
            assert original.content == delivered.content != latest.content

    def test_download_wrong_session(self, client):
        resp = client.get("/api/download?session_id=nonexistent000000")
        assert resp.status_code == 404

    def test_download_requires_auth(self, unauth_client):
        """Download endpoint requires authentication."""
        resp = unauth_client.get("/api/download?session_id=nonexistent000000")
        assert resp.status_code == 401


@pytest.mark.web
def test_unverified_dwg_keeps_the_edited_dxf_available(client, monkeypatch):
    import ezdxf
    from ezdxf.addons import odafc

    source = Path(__file__).parents[1] / "fixtures/revision/title_blocks/native-issued.dxf"
    uploaded = client.post("/api/upload", files={"file": ("sheet.dxf", source.read_bytes())})
    session = {"session_id": uploaded.json()["session_id"]}
    client.post("/api/plan", json={**session, "prompt": "move the first line east 24 units"})
    assert client.post("/api/apply", json=session).status_code == 200
    original = client.get("/api/download", params=session).content
    assert original != source.read_bytes()
    target = {**session, "format": "dwg"}

    def unreadable(path):
        raise OSError("/private/staging")

    monkeypatch.setattr(odafc, "export_dwg", lambda doc, dest: Path(dest).write_bytes(b"DWG"))
    monkeypatch.setattr(odafc, "readfile", unreadable)
    response = client.get("/api/download", params=target)
    assert response.status_code == 422 and "Download the edited DXF" in response.json()["detail"]
    assert "private" not in response.text
    assert client.get("/api/download", params=session).content == original
    monkeypatch.setattr(odafc, "readfile", lambda path: ezdxf.readfile(source))
    assert client.get("/api/download", params=target).content == b"DWG"
