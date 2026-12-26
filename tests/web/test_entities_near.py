"""Tests for POST /api/entities/near — entity picking for viewer selection."""

from __future__ import annotations

import pytest

starlette = pytest.importorskip("starlette", reason="web backend tests require fastapi/starlette")


@pytest.mark.web
class TestEntitiesNear:
    """Tests for the /api/entities/near endpoint."""

    def test_returns_entities_near_known_position(self, client, upload_dxf):
        session_id, file_info = upload_dxf
        # Use a large radius to ensure we find at least one entity
        resp = client.post(
            "/api/entities/near",
            json={"session_id": session_id, "x": 0.0, "y": 0.0, "radius": 100_000.0, "limit": 3},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "entities" in data
        # The sample DXF has entities, so we should find at least one near origin with big radius
        # (if sample has entities with insert_point, this will find them)

    def test_returns_empty_when_far_from_entities(self, client, upload_dxf):
        session_id, _ = upload_dxf
        # Use a position very far away with a tiny radius
        resp = client.post(
            "/api/entities/near",
            json={"session_id": session_id, "x": 999_999.0, "y": 999_999.0, "radius": 1.0},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["entities"] == []

    def test_respects_limit_parameter(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/entities/near",
            json={"session_id": session_id, "x": 0.0, "y": 0.0, "radius": 100_000.0, "limit": 1},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["entities"]) <= 1

    def test_entity_fields(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/entities/near",
            json={"session_id": session_id, "x": 0.0, "y": 0.0, "radius": 100_000.0, "limit": 1},
        )
        assert resp.status_code == 200
        data = resp.json()
        if data["entities"]:
            entity = data["entities"][0]
            assert "handle" in entity
            assert "entity_type" in entity
            assert "layer" in entity
            assert "label" in entity
            assert "bounds" in entity
            bounds = entity["bounds"]
            assert all(k in bounds for k in ("minX", "minY", "maxX", "maxY"))

    def test_404_for_invalid_session(self, client):
        resp = client.post(
            "/api/entities/near",
            json={"session_id": "nonexistent", "x": 0.0, "y": 0.0},
        )
        assert resp.status_code == 404

    def test_400_when_no_drawing_loaded(self, client):
        """Session exists but no context loaded — should return 400."""
        from web.backend.main import session_mgr

        session = session_mgr.create("test-user-123")
        session.context = None  # Ensure no context

        resp = client.post(
            "/api/entities/near",
            json={"session_id": session.session_id, "x": 0.0, "y": 0.0},
        )
        assert resp.status_code == 400

    def test_default_radius_and_limit(self, client, upload_dxf):
        """Omitting radius and limit uses defaults (50, 5)."""
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/entities/near",
            json={"session_id": session_id, "x": 0.0, "y": 0.0},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["entities"]) <= 5


@pytest.mark.web
def test_pick_native_strokes_without_selecting_arc_chords_or_hidden_layouts(client, tmp_path):
    import ezdxf

    doc = ezdxf.new()
    model = doc.modelspace()
    wall = model.add_line((0, 0), (1000, 0)).dxf.handle
    sheet = doc.layouts.new("Floor plan")
    paper_wall = sheet.add_line((125, 0), (175, 0)).dxf.handle
    circle = model.add_circle((300, 40), 25).dxf.handle
    arc = model.add_arc((400, 40), 25, 300, 60).dxf.handle
    curved = model.add_lwpolyline([(500, 40, 1), (520, 40, 0)], format="xyb").dxf.handle
    classic = model.add_polyline2d([(600, 40), (620, 40)])
    classic.vertices[0].dxf.bulge = -1
    closed = model.add_lwpolyline([(700, 40), (720, 40), (720, 60)], close=True).dxf.handle
    path = tmp_path / "strokes.dxf"
    doc.saveas(path)
    sid = client.post("/api/upload", files={"file": (path.name, path.read_bytes())}).json()

    def hits(x, y, **options):
        response = client.post(
            "/api/entities/near",
            json={"session_id": sid["session_id"], "x": x, "y": y, "radius": 0.01, **options},
        )
        response.raise_for_status()
        return response.json()["entities"]

    overlap = hits(150, 0)
    assert [(hit["handle"], hit["space"]) for hit in overlap] == [
        (wall, "Model"),
        (paper_wall, "Floor plan"),
    ]
    assert hits(150, 0, space="floor PLAN")[0]["handle"] == paper_wall
    assert hits(150, 0.25, radius=0.5, space="Model")[0]["distance"] == pytest.approx(0.25)
    assert hits(900, 0)[0]["handle"] == wall
    assert hits(325, 40)[0]["handle"] == circle
    assert hits(300, 40) == []
    assert hits(425, 40)[0]["handle"] == arc
    assert hits(375, 40) == []
    picked_curve = hits(510, 30)[0]
    assert picked_curve["handle"] == curved
    assert picked_curve["bounds"]["minY"] == pytest.approx(30)
    assert hits(510, 40) == []
    assert hits(610, 50)[0]["handle"] == classic.dxf.handle
    assert hits(610, 30) == []
    assert hits(710, 50)[0]["handle"] == closed
    assert len(hits(720, 40)) == 1


@pytest.mark.web
def test_cold_pick_keeps_api_responsive_and_reuses_the_index(client, upload_dxf, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from cad_dxf_agent.core import drawing_picker

    started, release = Event(), Event()
    built = []
    real_picker = drawing_picker.DrawingPicker

    def waiting_picker(entities):
        built.append(len(entities))
        started.set()
        if not release.wait(10):
            raise AssertionError("Test did not release the picker")
        return real_picker(entities)

    monkeypatch.setattr(drawing_picker, "DrawingPicker", waiting_picker)
    query = {"session_id": upload_dxf[0], "x": 10, "y": 10}
    with ThreadPoolExecutor(max_workers=2) as requests:
        pick = requests.submit(client.post, "/api/entities/near", json=query)
        try:
            assert started.wait(5)
            assert requests.submit(client.get, "/api/health").result(timeout=3).status_code == 200
        finally:
            release.set()
        pick.result(timeout=5).raise_for_status()
    client.post("/api/entities/near", json=query).raise_for_status()
    assert len(built) == 1
