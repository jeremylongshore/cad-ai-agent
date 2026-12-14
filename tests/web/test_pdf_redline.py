from pathlib import Path


def test_redline_session_scope_and_native_source(client, auth_user):
    seed = Path(__file__).parents[1] / "fixtures/revision/redline"
    pdf = (seed / "comments.pdf").read_bytes()
    drawing = (seed / "issued.dxf").read_bytes()
    upload = client.post("/api/upload", files={"file": ("comments.pdf", pdf, "application/pdf")})
    params = {"session_id": upload.json()["session_id"], "page": "2", "slot": "1"}
    url = "/api/pdf/redline"
    files = {"drawing": ("issued.dxf", drawing)}
    assert client.post(url, data=params, files={"drawing": ("copy.pdf", pdf)}).status_code == 422
    reviewed = client.post(url, data=params, files=files)
    assert reviewed.status_code == 200 and reviewed.json()["status"] == "ready"
    changed = {
        "drawing": ("issued.dxf", drawing + b"\n"),
        "approved": ("preview.json", reviewed.content),
    }
    assert (
        client.post(url, data={"session_id": params["session_id"]}, files=changed).status_code
        == 422
    )
    auth_user["uid"] = "different-cad-reviewer"
    assert client.post(url, data=params, files=files).status_code == 404


def test_location_is_source_scoped_and_read_only(client, auth_user):
    seed = Path(__file__).parents[1] / "fixtures/revision/registration"
    pdf = (seed / "grid.pdf").read_bytes()
    upload = client.post("/api/upload", files={"file": ("grid.pdf", pdf, "application/pdf")})
    params = {"session_id": upload.json()["session_id"], "page": "1", "slot": "1", "locate": "true"}
    files = {"drawing": ("grid.dxf", (seed / "grid.dxf").read_bytes())}
    url = "/api/pdf/redline"
    located = client.post(url, data=params, files=files)
    assert located.status_code == 200 and located.json()["model_corners"][0] == [430, 1480]
    assert client.post(url, data={**params, "handle": "32"}, files=files).status_code == 422
    assert (
        client.post(
            url, data=params, files={**files, "approved": ("report.json", located.content)}
        ).status_code
        == 422
    )
    outside = client.post(url, data={**params, "slot": "2"}, files=files)
    assert outside.status_code == 200 and outside.json()["model_corners"] is None
    auth_user["uid"] = "other-reviewer"
    assert client.post(url, data=params, files=files).status_code == 404


def test_registered_handle_requires_exclusive_selection(client, auth_user):
    seed = Path(__file__).parents[1] / "fixtures/revision/footprint"
    upload = client.post(
        "/api/upload",
        files={"file": ("piping.pdf", (seed / "piping.pdf").read_bytes(), "application/pdf")},
    )
    params = {
        "session_id": upload.json()["session_id"],
        "page": "1",
        "slot": "1",
        "registered_handle": "3E",
    }
    files = {"drawing": ("piping.dxf", (seed / "piping.dxf").read_bytes())}
    for extra in [{"locate": "true"}, {"handle": "3E"}]:
        assert (
            client.post("/api/pdf/redline", data={**params, **extra}, files=files).status_code
            == 422
        )
    result = client.post("/api/pdf/redline", data=params, files=files)
    assert (
        result.status_code == 200 and result.json()["registration"]["targets"][0]["handle"] == "3E"
    )
    auth_user["uid"] = "different-reviewer"
    assert client.post("/api/pdf/redline", data=params, files=files).status_code == 404
