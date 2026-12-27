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


def _request(client, body, grid=False):
    inventory = client.post(URL, json=body)
    assert inventory.status_code == 200, inventory.text
    data = inventory.json()
    target = "text" if grid else "5C"
    table = next(
        t for t in data["tables"] if t["target"] == target and (not grid or t["layout"] == "Grid")
    )
    selection = {
        "layout": table["layout"],
        "target": target,
        "rows": [["7C", "7D", "7E", "7F"], ["80", "81", "82", "83"]]
        if grid
        else table["suggested_rows"],
        "entry": {
            "revision": "C",
            "date": "2026-12-25",
            "description": "Coordination update",
            "initials": "JD",
        },
    }
    preview = client.post(
        URL, json={**body, "source_sha256": data["source_sha256"], "selection": selection}
    )
    assert preview.status_code == 200 and preview.json()["destination"] == (2 if grid else 3)
    return {
        **body,
        "preview_json": preview.text,
        "approval": {
            "preview_sha256": sha256(preview.content).hexdigest(),
            "reviewer": "Seeded operator",
        },
    }


@pytest.mark.parametrize("grid", [False, True])
def test_owner_issues_exact_working_snapshot(client, opened_sheet, auth_user, tmp_path, grid):
    import io
    from zipfile import ZipFile

    from web.backend.main import session_mgr

    from cad_dxf_agent.core.issue_revision import verify_issue

    session = session_mgr.get(opened_sheet["session_id"], auth_user["uid"])
    original = session.original_path.read_bytes()
    changed = original.replace(b"Issued for review", b"Review submitted")
    session.working_path = tmp_path / "working.dxf"
    session.working_path.write_bytes(changed)
    body = _request(client, opened_sheet, grid)
    url = URL + "/issue"
    response = client.post(url, json=body)
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert client.post(url, json=body).content == response.content
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [
            "source.dxf",
            "issue/issued.dxf",
            "issue/preview.json",
            "issue/receipt.json",
        ]
        assert archive.read("source.dxf") == changed
        assert archive.read("issue/preview.json").decode() == body["preview_json"]
        archive.extractall(tmp_path)
    receipt = verify_issue(tmp_path / "source.dxf", tmp_path / "issue")
    assert receipt.row == (2 if grid else 3)
    assert [c.after for c in receipt.changes] == ["C", "2026-12-25", "Coordination update", "JD"]
    assert session.working_path.read_bytes() == changed
    assert session.original_path.read_bytes() == original
    assert session.edited_path is None
    session.working_path.write_bytes(original)
    assert client.post(url, json=body).status_code == 409
    assert session.working_path.read_bytes() == original


def test_issue_rejects_foreign_or_changed_approval(client, opened_sheet, auth_user, monkeypatch):
    url = URL + "/issue"
    body = _request(client, opened_sheet)
    assert client.post(url, json=opened_sheet).status_code == 422
    assert (
        client.post(url, json={**body, "preview_json": body["preview_json"] + " "}).status_code
        == 409
    )
    changed = body["preview_json"].replace("Coordination update", "A different entry")
    # Altering the destination handle without changing the source must fail even when re-hashed.
    changed = changed.replace('"handle":"60"', '"handle":"61"')
    assert '"handle":"61"' in changed
    assert (
        client.post(
            url,
            json={
                **body,
                "preview_json": changed,
                "approval": {
                    "reviewer": "JD",
                    "preview_sha256": sha256(changed.encode()).hexdigest(),
                },
            },
        ).status_code
        == 409
    )
    monkeypatch.setitem(auth_user, "uid", "someone-else")
    assert client.post(url, json=body).status_code == 404


def test_issue_requires_authentication(unauth_client):
    assert unauth_client.post(URL + "/issue", json={}).status_code == 401


def test_issue_uses_sealed_partial_output_and_refuses_changed_archive(
    client, opened_sheet, auth_user, tmp_path
):
    import io
    import json
    from zipfile import ZipFile

    import ezdxf
    from web.backend.main import session_mgr

    doc = ezdxf.readfile(SHEET)
    doc.blocks.new("UNBOUND", dxfattribs={"flags": 4, "xref_path": "unavailable.dxf"})
    doc.modelspace().add_blockref("UNBOUND", (90, 80))
    doc.modelspace().add_line((50, 60, -3), (64, 60, 10), dxfattribs={"layer": "NEW-LINES"})
    revision = tmp_path / "revised.dxf"
    doc.saveas(revision)
    assert (
        client.post(
            "/api/revision/upload",
            params=opened_sheet,
            files={"file": (revision.name, revision.read_bytes())},
        ).status_code
        == 200
    )
    ops = client.post("/api/revision/diff", json=opened_sheet).json()["ops"]
    changes = [{"op_id": op["op_id"], "action": "approve"} for op in ops]
    assert (
        client.post(
            "/api/revision/approve", json={**opened_sheet, "approvals": changes}
        ).status_code
        == 200
    )
    run = client.post(
        "/api/revision/apply", json=opened_sheet, headers={"Idempotency-Key": "issue-partial"}
    ).json()
    assert run["apply_outcome"] == "partial"
    source = {**opened_sheet, "run": {k: run[k] for k in ("run_id", "bundle_sha256")}}
    body = _request(client, source, True)
    url = URL + "/issue"
    delivered = client.post(url, json=body)
    assert delivered.status_code == 200, delivered.text[:200]
    session = session_mgr.get(opened_sheet["session_id"], auth_user["uid"])
    sealed = session.bundle_dir / "revision_bundle.zip"
    with ZipFile(io.BytesIO(delivered.content)) as archive, ZipFile(sealed) as bundle:
        report = json.loads(archive.read("revision-run.json"))
        assert report["outcome"] == "partial" and report["run_id"] == run["run_id"]
        assert sorted(op["success"] for op in report["operations"]) == [False, True]
        assert "output_path" not in report
        assert archive.read("source.dxf") == bundle.read(f"master.partial.{run['run_id']}.dxf")
        assert report["source_sha256"] == sha256(archive.read("source.dxf")).hexdigest()
        path = tmp_path / "issued.dxf"
        path.write_bytes(archive.read("issue/issued.dxf"))
        output = ezdxf.readfile(path)
        assert tuple(output.modelspace().query('LINE[layer=="NEW-LINES"]').first.dxf.end) == (
            64,
            60,
            10,
        )
        assert output.entitydb["80"].dxf.text == "C"
    assert sha256(sealed.read_bytes()).hexdigest() == run["bundle_sha256"]
    assert session.working_path.read_bytes() == SHEET.read_bytes()
    wrong = {
        **body,
        "run": {**body["run"], "run_id": "ffffffff" if run["run_id"] != "ffffffff" else "eeeeeeee"},
    }
    assert client.post(url, json=wrong).status_code == 409
    sealed.write_bytes(sealed.read_bytes() + b" ")
    assert client.post(url, json=body).status_code == 409


def test_issue_rechecks_drawing_set_owner_and_saved_bytes(client, monkeypatch, auth_user):
    from web.backend import main

    from cad_dxf_agent.core.document_store import InMemoryDocumentStore
    from tests.web.test_xref_delivery import digest, upload

    store = InMemoryDocumentStore()
    monkeypatch.setattr(main, "_document_store", store)
    data = {"host": "host.dxf"}
    data["reviewed"] = digest(client.post("/api/xrefs", files=upload("combined.zip"), data=data))
    result = client.post("/api/xrefs/save", files=upload("combined.zip"), data=data)
    assert result.status_code == 200, result.text
    key = result.json()["document"]["doc_id"]
    session = client.post(f"/api/documents/{key}/load").json()["session_id"]
    request = _request(client, {"session_id": session})
    route = URL + "/issue"
    with monkeypatch.context() as other:
        other.setitem(auth_user, "uid", "different-user")
        assert client.post(route, json=request).status_code == 404
    original = store._file_data[key]
    store._file_data[key] = b"changed"
    assert client.post(route, json=request).status_code == 409
    store._file_data[key] = original
    assert client.post(route, json=request).status_code == 200


def test_native_comparison_binds_active_source_and_table(client):
    from cad_dxf_agent.core.native_table import select_native
    from cad_dxf_agent.core.revision_table import review_table

    before = SHEET.with_name("native-issued.dxf")
    data = SHEET.with_name("native-revised.dxf").read_bytes()
    upload = client.post(
        "/api/upload",
        files={"file": ("native-revised.dxf", data, "application/octet-stream")},
    )
    session = {"session_id": upload.json()["session_id"]}
    report = client.post(URL, json=session).json()
    current = next(t for t in report["tables"] if t["kind"] == "native")
    assert current["native"]["rows"][4][2]["value"] == "Valve relocated"
    prior = select_native(review_table(before), "A-301", "34")
    baseline = {"target": "34", "layout": "A-301", "snapshot": prior.model_dump_json()}
    body = {**session, "baseline": baseline}
    assert client.post(URL, json=body).status_code == 422
    body["source_sha256"] = prior.source_sha256
    assert client.post(URL, json=body).status_code == 409
    body["source_sha256"] = report["source_sha256"]
    comparison = client.post(URL, json=body).json()
    assert comparison["source_sha256"] == sha256(data).hexdigest()
    assert comparison["original_sha256"] == prior.source_sha256
    assert comparison["version"] == 6
    assert comparison["graphics"] == current["native"]["graphics"]
    assert comparison["original_graphics"]["locked"]
    assert comparison["original_graphics"]["block"]["checked"] == 17
    previous = before.with_name("native-v1.json").read_text()
    legacy = {**body, "baseline": {**baseline, "snapshot": previous}}
    replay = client.post(URL, json=legacy).json()
    assert replay["version"] == 1 and "graphics" not in replay
    assert [(c["row"], c["column"], c["action"]) for c in comparison["changes"]] == [
        (1, 2, "review"),
        (1, 3, "review"),
        (1, 4, "review"),
        (3, 3, "changed"),
        (4, 4, "cleared"),
        (5, 1, "filled"),
        (5, 2, "filled"),
        (5, 3, "filled"),
        (5, 4, "filled"),
    ]
    for invalid in (
        {"layout": "Model"},
        {"target": "42"},
        {"snapshot": '{"target":"34",' + baseline["snapshot"][1:]},
        {"snapshot": prior.model_copy(update={"rows": prior.rows[:-1]}).model_dump_json()},
    ):
        payload = {**body, "baseline": {**baseline, **invalid}}
        assert client.post(URL, json=payload).status_code == 422
    assert client.post(URL, json=session).json() == report


def test_linked_native_report_replays_the_snapshot_version(client):
    import json
    from copy import deepcopy

    source = SHEET.with_name("native-linked.dxf")
    upload = client.post(
        "/api/upload",
        files={"file": (source.name, source.read_bytes(), "application/octet-stream")},
    )
    session = {"session_id": upload.json()["session_id"]}
    report = client.post(URL, json=session).json()
    native = next(t["native"] for t in report["tables"] if t["kind"] == "native")
    assert native["version"] == 6
    linked = native["graphics"]["linked"]
    assert linked["checked"] == 17 and len(linked["mismatches"]) == 3

    def compare(snapshot):
        return client.post(
            URL,
            json={
                **session,
                "source_sha256": report["source_sha256"],
                "baseline": {"layout": "A-301", "target": "34", "snapshot": snapshot},
            },
        )

    current = compare(json.dumps(native)).json()
    assert current["original_graphics"]["linked"] == current["graphics"]["linked"] == linked
    previous = compare(source.with_name("native-linked-v3.json").read_text()).json()
    assert previous["version"] == 3
    assert all("linked" not in previous[key] for key in ("graphics", "original_graphics"))
    assert compare(json.dumps(dict(native, version=3))).status_code == 422
    altered = deepcopy(native)
    altered["graphics"]["linked"]["mismatches"][0]["sources"] = []
    assert compare(json.dumps(altered)).status_code == 422
    assert client.post(URL, json=session).json() == report


def test_frame_issue_checks_positions_and_returns_four_new_handles(client, tmp_path):
    import io
    import json
    from zipfile import ZipFile

    from cad_dxf_agent.core.issue_revision import verify_issue

    source = SHEET.with_name("frame.dxf").read_bytes()
    upload = client.post("/api/upload", files={"file": ("frame.dxf", source)})
    session = {"session_id": upload.json()["session_id"]}
    inventory = client.post(URL, json=session).json()
    frame = next(t for t in inventory["tables"] if t["target"] == "34")
    selection = {
        "layout": "Model",
        "target": "34",
        "rows": frame["suggested_rows"],
        "entry": {"revision": "A", "date": "2026-12-26", "description": "Pipe", "initials": "JS"},
    }
    preview = client.post(
        URL, json={**session, "source_sha256": inventory["source_sha256"], "selection": selection}
    )
    report = preview.json()
    assert report["destination"] == 1
    assert all(not cell["handle"] for cell in report["current"][0])

    def issue(data):
        approval = {"preview_sha256": sha256(data).hexdigest(), "reviewer": "Seeded operator"}
        return client.post(
            URL + "/issue", json={**session, "preview_json": data.decode(), "approval": approval}
        )

    report["current"][0][0]["position"][0] += 1
    assert issue(json.dumps(report).encode()).status_code == 409
    response = issue(preview.content)
    assert response.status_code == 200
    assert issue(preview.content).content == response.content
    with ZipFile(io.BytesIO(response.content)) as packet:
        assert packet.read("source.dxf") == source
        packet.extractall(tmp_path)
    receipt = verify_issue(tmp_path / "source.dxf", tmp_path / "issue")
    assert len({c.handle for c in receipt.changes}) == 4
    assert client.post(URL, json=session).json() == inventory


def test_approval_cannot_override_a_nonprinting_layer(client, opened_sheet, auth_user, tmp_path):
    import json

    import ezdxf
    from web.backend.main import session_mgr

    session = session_mgr.get(opened_sheet["session_id"], auth_user["uid"])
    previous = _request(client, opened_sheet, False)
    doc = ezdxf.readfile(session.original_path)
    doc.layers.new("Draft").dxf.plot = 0
    doc.entitydb["60"].dxf.layer = "Draft"
    session.working_path = tmp_path / "working.dxf"
    doc.saveas(session.working_path)
    before = session.working_path.read_bytes()
    payload = {
        **opened_sheet,
        "source_sha256": sha256(before).hexdigest(),
        "selection": json.loads(previous["preview_json"])["selection"],
    }
    preview = client.post(URL, json=payload)
    assert preview.json()["destination"] is None
    assert "Layer Draft does not plot (ATTRIB 60)" in preview.json()["problems"]
    assert client.post(URL + "/issue", json=previous).status_code == 409
    request = {
        **opened_sheet,
        "preview_json": preview.text,
        "approval": {"reviewer": "JD", "preview_sha256": sha256(preview.content).hexdigest()},
    }
    refusal = client.post(URL + "/issue", json=request)
    assert refusal.status_code == 422 and "No copy issued" in refusal.text
    assert session.working_path.read_bytes() == before
