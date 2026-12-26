"""Tests for the distribution manifest guard."""

from scripts.verify_dist import find_forbidden_members


def test_generated_frontend_members_are_rejected() -> None:
    names = [
        "cad_dxf_agent-0.13.0/src/cad_dxf_agent/__init__.py",
        "cad_dxf_agent-0.13.0/web/frontend/node_modules/react/index.js",
        "cad_dxf_agent-0.13.0/web/frontend/dist/index.html",
    ]

    assert find_forbidden_members(names) == names[1:]


def test_frontend_source_is_allowed() -> None:
    names = ["cad_dxf_agent-0.13.0/web/frontend/src/App.jsx"]

    assert find_forbidden_members(names) == []


def test_local_tracker_cache_and_dotenv_are_excluded():
    names = [
        ".beads",
        "cad_dxf_agent-0.12.0/.beads-credential-key",
        "cad_dxf_agent-0.12.0/.beads/backup/issues.jsonl",
        ".import_linter_cache/graph.json",
        "cad_dxf_agent-0.12.0/uv.lock",
        "nested/.beads/dolt-server.log",
        ".env",
        ".env/lib/example.py",
        "web/frontend/.env.test",
        "cad_dxf_agent-0.12.0/.env.local",
    ]
    assert find_forbidden_members(names) == names


def test_documented_env_template_and_similar_names_are_allowed():
    names = [
        "cad_dxf_agent-0.12.0/.env.example",
        ".beads-guide.md",
        "frontend/environment.py",
        "web/frontend/package-lock.json",
        "cad_dxf_agent/examples/office/issued.dxf",
    ]
    assert find_forbidden_members(names) == []
