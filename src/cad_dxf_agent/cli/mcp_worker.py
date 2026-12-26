"""One read-only CAD operation in private staging. Never speak on protocol streams."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .mcp_contract import MAX_REPORT, TOOLS, Analyze, Request


def execute(request: Request, files: dict[str, Path]) -> tuple[dict, list[str]]:
    if isinstance(request, Analyze):
        from ..core.drawing_summarizer import summarize_drawing
        from ..core.dxf_reader import load_dxf
        from ..core.zone_detector import detect_zones

        if files["drawing"].suffix.lower() != ".dxf":
            raise ValueError("Choose a DXF drawing.")
        context = load_dxf(files["drawing"])
        report = summarize_drawing(context, zones=detect_zones(context))
        return report.model_dump(mode="json"), report.zone_warnings
    raise ValueError("Unsupported operation.")


def main() -> None:
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > 2 * 1024**3:
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, hard))
    from ..core.review import ReviewError

    try:
        job = json.loads(Path("request.json").read_bytes())
        request = TOOLS[job["operation"]].model_validate(job["arguments"])
        files = {key: Path(name) for key, name in job["files"].items()}
        value, warnings = execute(request, files)
        output = json.dumps(
            {"value": value, "warnings": warnings}, allow_nan=False, separators=(",", ":")
        )
        if len(output) > MAX_REPORT:
            output = '{"reason":"limit","detail":"Report exceeds 4 MiB."}'
    except ValueError as exc:
        reason = exc.reason if isinstance(exc, ReviewError) else "invalid"
        detail = str(exc)
        if "/" in detail or "\\" in detail or not detail.isprintable():
            detail = "Check the selected sources and operation parameters."
        output = json.dumps({"reason": reason, "detail": detail[:256]})
    except Exception:
        output = '{"reason":"invalid","detail":"Unable to read the selected drawing."}'
    Path("response.json").write_bytes(output.encode("ascii"))


if __name__ == "__main__":
    main()
