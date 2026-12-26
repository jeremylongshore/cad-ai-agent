# Code Review Style Guide — cad-dxf-agent

## Project Context
Local-first DXF layout editor evolving into a Drawing Intelligence Platform.
LLM returns structured JSON operations (never raw DXF). Original files never modified.

For a local first-run review, start the browser with `docker compose up --build`, open `http://localhost:3000`, choose **Open example office plan** and send **Summarize this drawing**. The temporary session should display six entities and leave the SQLite library unchanged. [Local and shared hosting](README.md#run-the-browser-app-locally)

For a private workstation on another machine, use the documented SSH tunnel. `CAD_BROWSER_PORT` sets the Compose host port. Verify the published address stays on loopback and that a restored library can open beside the primary one. [Personal remote access](README.md#use-your-workstation-over-ssh)

For a team deployment review, check the operator’s Firebase Auth, Firestore, and Cloud Storage configuration. For a personal workstation, verify the example with local SQLite and the default mock planner. A personal workstation needs no domain or Firebase project. [Team hosting](README.md#host-the-browser-app-for-a-team)

## Review Priorities
1. **Safety**: Protected layers (TITLE, TITLEBLOCK, SEAL, REVISION) must never be editable
2. **LLM boundary**: LLM must never produce raw DXF — only structured EditOperation objects
3. **Determinism**: Revision notes, file IDs, and apply logic must be deterministic
4. **Schema contracts**: Pydantic models are the source of truth for data shapes
5. **Test coverage**: New code needs tests; coverage threshold is 65%

Review physical quantities against the model units or the confirmed PDF viewport and its
reference endpoints. For a scan or mixed PDF, verify the original-page preview, the
import-loss report and the takeoff response for missing geometry. Check feature branches for their Beads plan and module sweep.
[Agent instructions](AGENTS.md#working-on-a-module)

## Patterns to Enforce
- Route model-backed edits through the configured planner provider. Exercise the built-in chat adapter with an offline response fixture and verify the resulting drawing. [Planner setup](README.md#plan-edits-with-a-local-model)
- Save-as workflow (original file untouched)
- Check each edit against `OpType` in `src/cad_dxf_agent/models/ops_schema.py` and the operation validator. Supported creation operations include lines, polylines, circles, arcs, text, and block inserts.
- Use the configuration names defined by each component, including `CAD_*` for the backend and `VITE_*` for frontend build settings.
- Conventional commits with Epic/Bead trailers

## Anti-patterns to Flag
- Hardcoded API keys or secrets
- Direct DXF manipulation outside edit_engine.py
- Skipping validation before apply
- Mutable global state in session handling
- Tests that depend on network calls without mocking
