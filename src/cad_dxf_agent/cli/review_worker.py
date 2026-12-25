"""Internal single-job entry point. Only the trusted parent supplies local paths."""

import sys
from pathlib import Path

from ..core.review import Reason, ReviewError
from ..core.review_drawings import SheetRequest, compare_sheets
from ..core.review_jobs import MAX_JOB_BYTES, Refusal, ReviewJob, SetRowRequest
from ..core.review_pdf_change import PdfChangeRequest, verify_change
from ..core.sheet_manifest import save_sidecar
from ..core.xref_delivery import DeliveryRequest, package_working_set, prepare_delivery
from ..core.xref_geometry import GeometryRequest, review_geometry
from ..core.xref_graph import XrefRequest, resolve_xrefs


def execute(job: ReviewJob, work: Path) -> None:
    request = job.request
    if isinstance(request, SheetRequest):
        save_sidecar(compare_sheets(request), work / "report.json")
    elif isinstance(request, SetRowRequest):
        from ..core.issue_packet import issue_packet
        from ..core.revision_table import review_table

        archive = work / "working.zip"
        package_working_set(work / "saved.zip", request.source, archive)
        if job.packet is not None:
            assert request.approval is not None
            run = work / "revision-run.json"
            issue_packet(
                request.source,
                (work / "preview.json").read_bytes(),
                request.approval,
                job.packet,
                drawing_set=archive,
                run_record=run.read_bytes() if run.exists() else None,
            )
        else:
            assert request.selection is not None
            preview = review_table(
                request.source, request.selection, request.source_sha256, drawing_set=archive
            )
            save_sidecar(preview, work / "report.json")
    elif isinstance(request, DeliveryRequest):
        save_sidecar(prepare_delivery(request, work, job.packet), work / "report.json")
    elif isinstance(request, GeometryRequest):
        save_sidecar(review_geometry(request), work / "report.json")
    elif isinstance(request, XrefRequest):
        save_sidecar(resolve_xrefs(request), work / "report.json")
    elif isinstance(request, PdfChangeRequest):
        from .pdf_change import _export_packet, _save_change

        change = verify_change(request)
        if job.packet is not None:
            _export_packet(change, request, job.packet, with_manifest=job.with_manifest)
        else:
            _save_change(change, work / "change.csv", request.before_source, request.after_source)
            save_sidecar(change, work / "report.json")
    else:
        from ..llm.review_redline import AppliedRedline, review_redline

        result = review_redline(request)
        if not isinstance(result, AppliedRedline):
            save_sidecar(result, work / "report.json")


def main(work: Path, payload: bytes) -> int:
    try:
        if len(payload) > MAX_JOB_BYTES:
            raise ReviewError("limit", "Request exceeds the review worker limit.")
        execute(ReviewJob.model_validate_json(payload, strict=True), work)
    except (ValueError, ImportError, ArithmeticError) as exc:
        # Return only public sheet decisions and package member diagnostics.
        reason: Reason = exc.reason if isinstance(exc, ReviewError) else "invalid"
        error = Refusal(
            reason=reason, detail=str(exc)[:512] if reason in {"sheet", "drawing_set"} else ""
        )
        (work / "error.json").write_text(error.model_dump_json(), encoding="utf-8")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.stdin.buffer.read(MAX_JOB_BYTES + 1)))
