# cad-dxf-agent (Claude Code plugin)

Deterministic DXF drawing analysis from natural language — **no LLM or API key
required at runtime**. The plugin ships a single skill, `cad-dxf-agent`, that
drives the `cad-analyze` and read-only `cad-revision --json diff` CLIs and reports the
findings with their evidence boundaries.

## Capabilities

| Capability | What it answers |
|---|---|
| compliance | built-in ADA / IBC / residential screening |
| health | drawing quality / QA (overlaps, text, orphan layers) |
| takeoff | automated quantity takeoff (counts, lengths, areas) |
| summary | plain-English drawing summary |
| rfi | RFIs generated from detected ambiguities |
| zones | closed-loop room/area detection with area calc |
| compare-takeoff | signed quantity changes between two native DXFs |
| review-takeoff | measured quantities, reviewer decisions and source evidence from a saved schedule |
| compare | revision diff between two DXFs (via `cad-revision`) |

## Prerequisite

Use Python 3.11 or 3.12 in an active virtual environment. The skill checks the help for the requested command before using an existing installation. Plugin 0.3.0 was tested with this exact package revision.

```bash
python -m pip install "cad-dxf-agent @ git+https://github.com/jeremylongshore/cad-ai-agent.git@f2b9cf3db195d68a572a86f34888f27d175513e7"
cad-analyze compare-takeoff --help
cad-analyze review-takeoff --help
```

For PDF source highlights, [prepare the native build dependencies](../README.md#install-the-patched-image-dependency). Run these commands from the current checkout root. The skill asks before installing packages.

```bash
python -m pip install -r web/backend/requirements-pillow.txt "cad-dxf-agent[draw] @ git+https://github.com/jeremylongshore/cad-ai-agent.git@f2b9cf3db195d68a572a86f34888f27d175513e7"
python scripts/verify_pillow.py
```

Continue with PDF highlights only after verification passes and `cad-analyze review-takeoff --help` lists `--pdf`.

## Use from a checkout

Start Claude Code from the repository root with the virtual environment active.

```bash
claude --plugin-dir ./plugin
```

Ask “Compare the quantities in issued.dxf and addendum.dxf in feet” or “Show the pending rows in schedule.json.” For an offline sample, first run `cad-analyze example --output office.zip`, extract the ZIP and give the skill the paths to the two drawings. The drawing commands run locally. Using Claude Code involves the model and permissions configured in that host.

Compliance output is deterministic screening over the implemented rules and
supported drawing evidence. It is not a complete code review, certification,
permit approval, or substitute for the responsible professional.

## License

Apache-2.0 — see [LICENSE](LICENSE). Source: <https://github.com/jeremylongshore/cad-ai-agent>.
