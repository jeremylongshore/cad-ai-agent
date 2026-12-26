# Contributing to cad-dxf-agent

## Getting Started

1. Fork the repository
2. Clone your fork
3. Create a virtual environment: `python -m venv .venv && source .venv/bin/activate`
4. [Prepare the native image build dependencies](README.md#install-the-patched-image-dependency) for your platform.
5. In the activated environment, update pip, install the development dependencies with the pinned image build, and verify it from the repository root.

   ```bash
   python -m pip install --upgrade pip
   python -m pip install -r web/backend/requirements-pillow.txt -e ".[dev]"
   python scripts/verify_pillow.py
   pre-commit install
   ```

## Development Workflow

1. Record the module plan and acceptance criteria in Beads, then create a feature branch from the intended PR base.
2. Make your changes
3. Run linting: `make lint format-check`
4. Run type checks: `mypy src/`
5. Run tests: `pytest`
6. Commit with a subject describing the change and a body explaining the reason and verification.
7. Run repo-sweep after completing the module. Open a PR against the intended base with the user-visible change, test evidence, limitations and Beads issue. [Agent workflow](AGENTS.md)

## Verify a Python build

Run `python -m build` and `python scripts/verify_dist.py dist` in a clean checkout.
The verifier compares the packaged DXF, PDF and IFC examples with that checkout.
Keep both `.gitignore` and `.hgignore` when copying or exporting the source.
Hatchling searches parent directories for each missing file and can copy those
rules into the source distribution. To check isolation, build a Git archive
under a directory that ignores `*.dxf` and `*.pdf` and compare the resulting
archives with the checkout build.

## Commit Message Convention

Use conventional commits:

- `feat:` — new feature
- `fix:` — bug fix
- `docs:` — documentation only
- `test:` — adding/updating tests
- `ci:` — CI/CD changes
- `chore:` — tooling, dependencies, scaffolding
- `refactor:` — code restructure without behavior change

Scope is optional but encouraged: `feat(core):`, `fix(llm):`, `test(validator):`

## Architecture Rules

- **LLM must never directly edit DXF text.** Planner returns structured ops only.
- **Protected layers are sacred.** Never bypass the validator for protected layers.
- **Save-as only.** Never overwrite original DXF files.
- **Local-first.** No cloud dependencies for core functionality.

## Testing

- Unit tests go in `tests/unit/`
- Fixtures go in `tests/fixtures/`
- Smoke tests go in `tests/smoke/`
- All mock planner tests must work without an API key

## Code Style

- Python 3.11+
- Formatting/linting: `ruff`
- Type hints: use them, checked by `mypy`
- Pydantic v2 for all schemas

See the [code of conduct](CODE_OF_CONDUCT.md) for community concerns and the [security policy](SECURITY.md) for private vulnerability reports.
