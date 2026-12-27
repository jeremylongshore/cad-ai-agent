"""Verify the returned schedule without opening it as another working drawing."""

import json
from hashlib import sha256

from cad_dxf_agent.core.native_row import check_native_row, plan_native_row
from cad_dxf_agent.models.revision_table import RevisionEntry
from tests.fixtures.revision.title_blocks.build_native import ROOT

URL = "/api/revision-table/native-row"
SOURCE = ROOT / "native-before.dxf"
RETURN = ROOT / "native-return.dxf"
ENTRY = RevisionEntry(revision="C", date="2026-12-26", description="Valve relocated", initials="TH")


def post(client, options, **uploads):
    return client.post(
        URL,
        data={"options": json.dumps(options)},
        files={
            key: ("returned.dxf" if key == "returned" else key + ".json", content)
            for key, content in uploads.items()
        },
    )


def open_sheet(client, path=SOURCE):
    data = path.read_bytes()
    response = client.post("/api/upload", files={"file": (path.name, data)})
    return dict(
        session_id=response.json()["session_id"],
        layout="A-301",
        target="34",
        source_sha256=sha256(data).hexdigest(),
    )


def saved_plan():
    plan = plan_native_row(SOURCE, "A-301", "34", ENTRY)
    return (plan.model_dump_json(indent=2) + "\n").encode()


def test_plan_reopen_and_verify_saved_check(client, auth_user):
    from web.backend.main import session_mgr

    options = open_sheet(client)
    result = post(client, dict(options, entry=ENTRY.model_dump()))
    assert result.status_code == 200, result.text
    assert result.content == saved_plan()
    # Preserve the exact reviewed bytes even when a CLI plan uses different spacing.
    saved = result.content.replace(b"\n", b"\r\n")
    options = open_sheet(client)
    assert post(client, options, plan=saved).content == result.content
    state = session_mgr.get(options["session_id"], auth_user["uid"])
    working = state.working_path
    returned = RETURN.read_bytes()
    approved = sha256(saved).hexdigest()
    approval = dict(options, approved=approved)
    response = post(client, approval, plan=saved, returned=returned)
    assert response.status_code == 200, response.text
    expected = check_native_row(SOURCE, RETURN, saved, approved)
    assert response.content == (expected.model_dump_json(indent=2) + "\n").encode()
    assert (
        post(client, approval, plan=saved, returned=returned, checked=response.content).content
        == response.content
    )
    altered = response.content.replace(b"Valve relocated", b"Different entry")
    assert post(client, approval, plan=saved, returned=returned, checked=altered).status_code == 422
    assert state.working_path == working
    assert (
        (working or state.original_path).read_bytes()
        == SOURCE.read_bytes()
        == state.original_path.read_bytes()
    )
    assert RETURN.read_bytes() == returned


def test_bound_to_current_owner_working_sheet_and_table(client, auth_user, monkeypatch, tmp_path):
    from web.backend.main import session_mgr

    options = open_sheet(client)
    saved = saved_plan()
    assert post(client, dict(options, target="35"), plan=saved).status_code == 422
    assert post(client, dict(options, layout="Model"), plan=saved).status_code == 422
    assert (
        post(
            client, dict(options, run={"run_id": "12345678", "bundle_sha256": "0" * 64}), plan=saved
        ).status_code
        == 409
    )
    session = session_mgr.get(options["session_id"], auth_user["uid"])
    session.working_path = tmp_path / "working.dxf"
    session.working_path.write_bytes(RETURN.read_bytes())
    assert post(client, options, plan=saved).status_code == 409
    monkeypatch.setitem(auth_user, "uid", "other")
    assert post(client, options, plan=saved).status_code == 404


def test_no_implied_approval_or_mixed_inputs(client, monkeypatch):
    from web.backend import revision_table

    options = open_sheet(client)
    saved = saved_plan()
    returned = RETURN.read_bytes()
    approval = dict(options, approved=sha256(saved).hexdigest())
    assert post(client, approval, plan=saved).status_code == 422
    assert post(client, approval, returned=returned).status_code == 422
    assert post(client, options, returned=returned, plan=saved).status_code == 422
    assert post(client, options, plan=saved, checked=saved).status_code == 422
    assert post(client, dict(options, entry=ENTRY.model_dump()), plan=saved).status_code == 422
    assert post(client, approval, returned=returned, plan=saved + b" ").status_code == 422
    assert post(client, options, plan=b'{"target": "34", "target": "35"}').status_code == 422
    assert post(client, dict(options, source="/tmp/other.dxf"), plan=saved).status_code == 422
    monkeypatch.setattr(revision_table, "MAX_UPLOAD_SIZE", 16)
    assert post(client, approval, returned=returned, plan=saved).status_code == 413
    monkeypatch.setattr(revision_table, "MAX_EVIDENCE", 16)
    assert post(client, options, plan=saved).status_code == 413


def test_return_errors_name_the_cell_and_allow_retry(client):
    saved = saved_plan()
    approval = dict(open_sheet(client), approved=sha256(saved).hexdigest())
    data = RETURN.read_bytes()
    for old, new, address in [
        (b"Pipe clearance", b"Earlier change", "R4C4"),
        (b"Valve relocated", b"Valve cancelled", "R5C4"),
    ]:
        result = post(client, approval, returned=data.replace(old, new), plan=saved)
        assert result.status_code == 422
        assert address in result.json()["detail"]
    assert post(client, approval, returned=data, plan=saved).status_code == 200
    locked = open_sheet(client, ROOT / "native-issued.dxf")
    failure = post(client, dict(locked, entry=ENTRY.model_dump()))
    assert failure.status_code == 422 and "Locked" in failure.json()["detail"]


def test_no_unauthenticated_row_review(unauth_client):
    assert post(unauth_client, {}).status_code == 401


def test_plan_uses_published_drawing_instead_of_working_original(client, tmp_path):
    import ezdxf

    original = open_sheet(client)
    body = {"session_id": original["session_id"]}
    doc = ezdxf.readfile(SOURCE)
    doc.modelspace().add_line((0, 0), (10, 10))
    revision = tmp_path / "revised.dxf"
    doc.saveas(revision)
    uploaded = client.post(
        "/api/revision/upload", params=body, files={"file": (revision.name, revision.read_bytes())}
    )
    assert uploaded.status_code == 200
    ops = client.post("/api/revision/diff", json=body).json()["ops"]
    assert len(ops) == 1
    changes = [{"op_id": ops[0]["op_id"], "action": "approve"}]
    assert (
        client.post("/api/revision/approve", json={**body, "approvals": changes}).status_code == 200
    )
    run = client.post(
        "/api/revision/apply", json=body, headers={"Idempotency-Key": "native-row"}
    ).json()
    published = {k: run[k] for k in ("run_id", "bundle_sha256")}
    inventory = client.post("/api/revision-table", json=dict(body, run=published)).json()
    digest = inventory["source_sha256"]
    assert digest != original["source_sha256"]
    options = dict(original, run=published, entry=ENTRY.model_dump())
    assert post(client, options).status_code == 409
    result = post(client, dict(options, source_sha256=digest))
    assert result.status_code == 200, result.text
    assert result.json()["original"]["source_sha256"] == digest
    assert post(client, original, plan=result.content).status_code == 422
