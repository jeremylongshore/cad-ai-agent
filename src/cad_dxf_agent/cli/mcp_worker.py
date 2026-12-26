"""One CAD operation in private staging. Never speak on protocol streams."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .mcp_contract import (
    IFC_TOOLS,
    MAX_REPORT,
    TOOLS,
    Analyze,
    CompareTakeoff,
    IfcFederate,
    IfcInventory,
    MatchSheets,
    PdfMeasure,
    Request,
    ReviewRedline,
)


def _measure(request: PdfMeasure, files: dict[str, Path]) -> dict:
    from ..core.pdf_measure import open_pdf_page
    from ..core.review_measure import area, document_calibration, length, path_length

    if request.kind != "area" and request.openings:
        raise ValueError("Only an area can have openings.")
    vertices = [(x, y) for x, y in request.vertices]
    with open_pdf_page(files["pdf"], request.page) as (frame, page):
        records = document_calibration(files["calibration"], frame, page).viewports
        if not any(record.frame == frame for record in records):
            raise ValueError("this page has no confirmed viewport")
        if request.kind == "length":
            if len(vertices) != 2:
                raise ValueError("Supply two endpoints for a length.")
            result = length(frame, (vertices[0], vertices[1]), records, request.unit)
            return result.model_dump(mode="json")
        if request.kind == "path":
            return path_length(frame, vertices, records, request.unit).model_dump(mode="json")
        holes = [[(x, y) for x, y in ring] for ring in request.openings]
        return area(frame, vertices, records, request.unit, openings=holes).model_dump(mode="json")


def execute(request: Request, files: dict[str, Path]) -> tuple[dict, list[str]]:
    if isinstance(request, Analyze):
        from ..core.drawing_summarizer import summarize_drawing
        from ..core.dxf_reader import load_dxf
        from ..core.zone_detector import detect_zones

        if files["drawing"].suffix.lower() != ".dxf":
            raise ValueError("Choose a DXF drawing.")
        context = load_dxf(files["drawing"])
        summary = summarize_drawing(context, zones=detect_zones(context))
        return summary.model_dump(mode="json"), summary.zone_warnings
    if isinstance(request, CompareTakeoff):
        from ..core.review_drawings import TakeoffRequest, compare_quantities

        quantities = compare_quantities(
            TakeoffRequest(
                before=files["before"],
                after=files["after"],
                unit=request.unit,
                join_mm=request.join_mm,
            )
        )
        warnings: list[str] = []
        for side, source in (("Before", quantities.before), ("After", quantities.after)):
            warnings.extend(f"{side}: {message}" for message in source.room_warnings)
            for kind, count in source.unmeasured_model_entities.items():
                warnings.append(f"{side}: {count} unmeasured {kind}")
            for kind in source.unsupported_types_in_file:
                warnings.append(f"{side}: unsupported {kind}")
            if source.excluded_paper_entities:
                warnings.append(f"{side}: {source.excluded_paper_entities} paper entities excluded")
        if any(row.delta is None for row in quantities.rows):
            warnings.append("Review unavailable quantities before using totals.")
        if not quantities.rows:
            warnings.append("No quantity rows.")
        return quantities.model_dump(mode="json"), warnings
    if isinstance(request, MatchSheets):
        from ..core.review_drawings import SheetRequest, compare_sheets

        sheets = compare_sheets(
            SheetRequest(
                before=files["before"],
                after=files["after"],
                resume=files.get("resume"),
            )
        )
        warnings = [
            f"{side}: {item.sheet} ({item.reason})"
            for side, items in (
                ("Before", sheets.unresolved_before),
                ("After", sheets.unresolved_after),
            )
            for item in items
        ]
        return sheets.model_dump(mode="json"), warnings
    if isinstance(request, PdfMeasure):
        return _measure(request, files), []
    if isinstance(request, ReviewRedline):
        from ..core.review_jobs import RedlineRequest
        from ..llm.review_redline import review_redline

        preview = review_redline(
            RedlineRequest(
                pdf=files["pdf"],
                drawing=files["drawing"],
                page=request.page,
                slot=request.slot,
                handle=request.handle,
                registered_handle=request.registered_handle,
                registration=files.get("registration"),
            )
        ).model_dump(mode="json")
        return preview, preview["messages"]
    raise ValueError("Unsupported operation.")


def _export(request: Request, files: dict[str, Path]) -> dict:
    """Reproduce a cached proposal on private copies. The worker never sees the destination."""
    from ..core.plan_converter import drawing_digest

    preview = Path("approved.json")
    if isinstance(request, ReviewRedline):
        import ezdxf

        from ..core.review_jobs import RedlineRequest
        from ..llm.review_redline import AppliedRedline, review_redline

        drawing = Path("verified.dxf")
        receipt = review_redline(
            RedlineRequest(
                pdf=files["pdf"], drawing=files["drawing"], approve=preview, output=drawing
            )
        )
        if (
            not isinstance(receipt, AppliedRedline)
            or drawing_digest(drawing) != receipt.output_sha256
        ):
            raise ValueError("Edited DXF verification failed.")
        if ezdxf.readfile(drawing).entitydb.get(receipt.affected_handle) is None:
            raise ValueError("Edited handle missing from saved DXF.")
        return {"sha256": receipt.output_sha256, "affected_handle": receipt.affected_handle}
    if isinstance(request, CompareTakeoff):
        from ..core.takeoff_comparison import TakeoffComparison
        from ..core.takeoff_review import QuantityReview, verified_source_drawings
        from .takeoff_exports import export_review_packet, open_quantity_packet

        review = QuantityReview.from_schedule(
            TakeoffComparison.model_validate_json(preview.read_bytes())
        )
        packet = Path("verified.zip")
        export_review_packet(review, files["before"], files["after"], packet, with_manifest=True)
        with open_quantity_packet(packet, require_manifest=True) as (reopened, before, after):
            if reopened != review:
                raise ValueError("Packet differs from the approved schedule.")
            with verified_source_drawings(reopened, before, after):
                return {"sha256": drawing_digest(packet), "pending_rows": len(review.schedule.rows)}
    raise ValueError("This report cannot be exported.")


def main() -> None:
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > 2 * 1024**3:
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, hard))
    from ..core.review import ReviewError

    try:
        job = json.loads(Path("request.json").read_bytes())
        if job.get("probe_ifc"):
            from .mcp_ifc import probe

            Path("response.json").write_bytes(json.dumps(probe()).encode("ascii"))
            return
        request = (TOOLS | IFC_TOOLS)[job["operation"]].model_validate(job["arguments"])
        files = {key: Path(name) for key, name in job["files"].items()}
        warnings: list[str]
        if job.get("export"):
            value, warnings, status = _export(request, files), [], "complete"
        elif isinstance(request, IfcInventory | IfcFederate):
            from .mcp_ifc import inspect_ifc

            value, warnings, status = inspect_ifc(request, files, job.get("ifc_alignment"))
        else:
            value, warnings = execute(request, files)
            status = "partial" if warnings else "complete"
            if isinstance(request, ReviewRedline):
                status = "review" if value["status"] == "needs_review" else "complete"
        output = json.dumps(
            {"value": value, "warnings": warnings, "status": status},
            allow_nan=False,
            separators=(",", ":"),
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
