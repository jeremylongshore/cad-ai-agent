"""Tests for POST /api/v2/prompt — intent-routed prompt endpoint."""

from __future__ import annotations

import pytest

starlette = pytest.importorskip("starlette", reason="web backend tests require fastapi/starlette")


class TestV2PromptAuth:
    def test_requires_auth(self, unauth_client):
        resp = unauth_client.post(
            "/api/v2/prompt",
            json={"session_id": "fake", "prompt": "move the wall"},
        )
        assert resp.status_code in (401, 403)

    def test_invalid_session(self, client):
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": "nonexistent", "prompt": "move the wall"},
        )
        assert resp.status_code == 404


class TestV2PromptRouting:
    def test_edit_plan_returns_plan_only(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "move entity A1 by 10,0"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_family"] == "edit_plan"
        assert data["response_type"] == "plan_only"
        assert "audit" in data
        assert data["audit"]["router_source"] == "heuristic"
        assert data["audit"]["router_time_ms"] >= 0

    def test_qna_returns_answer(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "what is on layer WALLS"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_family"] == "qna"
        assert data["response_type"] == "answer_only"
        assert data["audit"]["total_request_time_ms"] is not None
        assert data["audit"]["context_build_time_ms"] is not None

    def test_summary_returns_answer_only(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "summarize this drawing"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_family"] == "summary"
        assert data["response_type"] == "answer_only"

    def test_empty_prompt_returns_clarification(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": ""},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["response_type"] == "needs_clarification"

    def test_gibberish_returns_clarification(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "asdfghjkl"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["response_type"] == "needs_clarification"

    def test_compare_without_revision_asks_for_upload(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "compare these drawings"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["task_family"] == "compare"
        assert data["response_type"] == "needs_clarification"
        assert "upload" in data["message"].lower() or "revision" in data["message"].lower()


class TestV2PromptAudit:
    def test_audit_metadata_present(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "delete entity A1"},
        )
        assert resp.status_code == 200
        audit = resp.json()["audit"]
        assert "trace_id" in audit
        assert "timestamp" in audit
        assert audit["router_time_ms"] is not None
        assert audit["total_request_time_ms"] is not None

    def test_edit_plan_has_latency_breakdown(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "move entity A1 by 5,5"},
        )
        assert resp.status_code == 200
        audit = resp.json()["audit"]
        assert audit["context_build_time_ms"] is not None
        assert audit["llm_time_ms"] is not None
        assert audit["validation_time_ms"] is not None

    def test_unsupported_has_total_time(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "summarize this drawing"},
        )
        audit = resp.json()["audit"]
        assert audit["total_request_time_ms"] is not None
        # Unsupported should be fast (no LLM call)
        assert audit["llm_time_ms"] is None


class TestV2PromptObjectiveWiring:
    """Verify that objective pipeline metadata flows through to API responses."""

    def test_response_has_request_class(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "move entity A1 by 10,0"},
        )
        data = resp.json()
        assert data["request_class"] == "modify"

    def test_response_has_objective_tag_when_matched(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "how much does this cost"},
        )
        data = resp.json()
        assert data["objective_tag"] == "cost_reduction"

    def test_response_has_document_family(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "what is on layer WALLS"},
        )
        data = resp.json()
        # document_family should be present (value depends on test fixture content)
        assert "document_family" in data
        assert data["document_family"] is not None

    def test_response_has_stage_pipeline(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "move entity A1 by 10,0"},
        )
        data = resp.json()
        assert data["stage_pipeline"] is not None
        assert "stages" in data["stage_pipeline"]
        assert "output_mode" in data["stage_pipeline"]

    def test_modify_pipeline_has_plan_preview(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "delete entity A1"},
        )
        data = resp.json()
        pipeline = data["stage_pipeline"]
        assert "plan" in pipeline["stages"]
        assert "preview" in pipeline["stages"]

    def test_estimate_pipeline_has_analyze(self, client, upload_dxf):
        session_id, _ = upload_dxf
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session_id, "prompt": "how many windows are there"},
        )
        data = resp.json()
        pipeline = data["stage_pipeline"]
        assert "analyze" in pipeline["stages"]


class TestV2PromptSelectionBinding:
    @pytest.fixture
    def session(self, upload_dxf, auth_user):
        from web.backend.main import session_mgr

        return session_mgr.get(upload_dxf[0], user_id=auth_user["uid"])

    def test_selected_entities_beyond_cap_and_subset_review(self, client, session, monkeypatch):
        from cad_dxf_agent.core import semantic_model

        monkeypatch.setattr(semantic_model, "ENTITY_CAP", 1)
        handles = [entity.handle for entity in session.context.entities[1:3]]
        sid = {"session_id": session.session_id}
        prompt = "Move selected by (-1.25, +2)"
        response = client.post(
            "/api/v2/prompt",
            json={
                **sid,
                "prompt": prompt,
                "selected_regions": [{"handles": [handles[0].lower()]}, {"handles": handles}],
            },
        )
        ops = response.json()["operations"]
        assert [op["target_handle"] for op in ops] == handles
        assert all(op["params"] == {"dx": -1.25, "dy": 2} for op in ops)
        assert session.conversation_history[0] == {"role": "user", "text": prompt}
        preview = client.post("/api/v2/preview", json={**sid, "selected_ops": [1]}).json()
        assert preview["data"]["selected_entity_handles"] == handles
        assert len(preview["operations"]) == 1

    def test_freeform_prompt_uses_selected_entity(self, client, session):
        selected = next(e for e in session.context.entities if e.entity_type.value == "TEXT")
        response = client.post(
            "/api/v2/prompt",
            json={
                "session_id": session.session_id,
                "prompt": "move the selected item 10 feet to the right",
                "selected_regions": [{"handles": [selected.handle]}],
            },
        )
        assert [op["target_handle"] for op in response.json()["operations"]] == [selected.handle]

    @pytest.mark.parametrize("failure", ["missing", "explicit", "provider", "blank", "limit"])
    def test_invalid_selection_invalidates_pending_edits(
        self, failure, client, session, monkeypatch
    ):
        from cad_dxf_agent.llm import planner
        from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

        selected, other = [e.handle for e in session.context.entities[:2]]
        sid = {"session_id": session.session_id}

        def propose(prompt, handles):
            return client.post(
                "/api/v2/prompt",
                json={**sid, "prompt": prompt, "selected_regions": [{"handles": handles}]},
            ).json()

        assert propose("Move selected by (1, 0)", [selected])["response_type"] == "plan_only"
        plan = client.post("/api/v2/preview", json=sid).json()["data"]["plan_id"]
        client.post(
            "/api/v2/approve", json={**sid, "plan_id": plan, "approved": True}
        ).raise_for_status()
        assert (
            client.post("/api/v2/apply", json={**sid, "plan_id": plan}).json()["data"]["status"]
            == "success"
        )
        delivered = client.get("/api/download", params=sid).content
        assert propose("Delete selected", [selected])["response_type"] == "plan_only"

        def wrong_target(**kwargs):
            assert [e["handle"] for e in kwargs["drawing_context"]["entities"]] == [selected]
            return ChangeSet(
                operations=[EditOperation(op_type=OpType.DELETE_ENTITY, target_handle=other)]
            )

        monkeypatch.setattr(planner, "run_planner", wrong_target)
        handles = {
            "missing": [selected, "FFFFFFF"],
            "blank": [" "],
            "limit": [f"{i:X}" for i in range(51)],
        }
        prompt = f"delete entity {other}" if failure == "explicit" else "delete the selected item"
        assert (
            propose(prompt, handles.get(failure, [selected]))["response_type"]
            == "needs_clarification"
        )
        for route in ("/api/v2/apply", "/api/v2/preview", "/api/apply"):
            assert client.post(route, json=sid).status_code == 400
        assert client.get("/api/download", params=sid).content == delivered

    def test_picked_layout_reaches_native_download(self, client, sample_dxf, tmp_path):
        import ezdxf

        source = ezdxf.readfile(sample_dxf)
        line = source.layouts.get("Layout1").add_line((1, 2), (3, 4))
        handle = line.dxf.handle
        source.saveas(sample_dxf)
        original = sample_dxf.read_bytes()
        sid = {
            "session_id": client.post(
                "/api/upload", files={"file": ("layout.dxf", original, "application/octet-stream")}
            ).json()["session_id"]
        }
        result = client.post(
            "/api/v2/prompt",
            json={
                **sid,
                "prompt": "Move selected by (2, -1)",
                "selected_regions": [{"handles": [handle]}],
            },
        ).json()
        assert result["operations"][0]["target_space"] == "Layout1"
        preview = client.post("/api/v2/preview", json=sid).json()
        assert preview["operations"][0]["target_space"] == "Layout1"
        plan = preview["data"]["plan_id"]
        client.post(
            "/api/v2/approve", json={**sid, "plan_id": plan, "approved": True}
        ).raise_for_status()
        assert (
            client.post("/api/v2/apply", json={**sid, "plan_id": plan}).json()["data"]["status"]
            == "success"
        )
        out = tmp_path / "approved-layout.dxf"
        out.write_bytes(client.get("/api/download", params=sid).content)
        reopened = ezdxf.readfile(out)
        assert tuple(reopened.entitydb[handle].dxf.start) == (3, 1, 0)
        assert tuple(reopened.entitydb[handle].dxf.end) == (5, 3, 0)
        assert (
            reopened.modelspace().query("LINE").first.dxf.end
            == source.modelspace().query("LINE").first.dxf.end
        )

    def test_protected_pick_is_still_blocked(self, client, session):
        handle = next(e.handle for e in session.context.entities if e.layer == "TITLE")
        sid = {"session_id": session.session_id}
        response = client.post(
            "/api/v2/prompt",
            json={
                **sid,
                "prompt": "Delete selected",
                "selected_regions": [{"handles": [handle]}],
            },
        ).json()
        assert response["validation"]["blockers"]
        assert client.post("/api/v2/preview", json=sid).json()["data"]["status"] == "blocked"

    def test_selected_command_without_a_pick_requests_selection(self, client, session):
        response = client.post(
            "/api/v2/prompt",
            json={
                "session_id": session.session_id,
                "prompt": "Move selected by (1, 0)",
            },
        ).json()
        assert not response["operations"]
        assert "Select" in response["message"]


class TestV2PromptNoFile:
    def test_no_file_loaded(self, client, auth_user):
        from web.backend.main import session_mgr

        session = session_mgr.create(user_id=auth_user["uid"])
        resp = client.post(
            "/api/v2/prompt",
            json={"session_id": session.session_id, "prompt": "move entity"},
        )
        assert resp.status_code == 400
        assert "No file loaded" in resp.json()["detail"]


class TestV2PromptEditPlanConcurrency:
    """Fix 3: session lock on EDIT_PLAN prevents state corruption."""

    def test_edit_plan_concurrent_requests_dont_corrupt(self, client, upload_dxf, auth_user):
        """Two rapid edit requests for same session produce valid state."""
        import concurrent.futures

        session_id, _ = upload_dxf

        def send_edit(prompt):
            return client.post(
                "/api/v2/prompt",
                json={"session_id": session_id, "prompt": prompt},
            )

        # Fire two edit requests concurrently
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(send_edit, "move entity A1 by 10,0")
            f2 = pool.submit(send_edit, "move entity A1 by 0,10")
            r1 = f1.result()
            r2 = f2.result()

        # Both should succeed (not error out)
        assert r1.status_code == 200
        assert r2.status_code == 200

        # Conversation history should have exactly 4 entries (2 user + 2 model),
        # not interleaved or corrupted
        from web.backend.main import session_mgr

        session = session_mgr.get(session_id, user_id=auth_user["uid"])
        user_entries = [e for e in session.conversation_history if e["role"] == "user"]
        model_entries = [e for e in session.conversation_history if e["role"] == "model"]
        assert len(user_entries) == 2
        assert len(model_entries) == 2
        # Entries should be properly interleaved: user, model, user, model
        for i in range(0, len(session.conversation_history), 2):
            assert session.conversation_history[i]["role"] == "user"
            assert session.conversation_history[i + 1]["role"] == "model"
