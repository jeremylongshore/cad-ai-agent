"""Run the native sheet parsers in a time-bounded process with disposable inputs."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import TypeAdapter

from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.review_drawings import SheetRequest
from cad_dxf_agent.core.review_jobs import ReviewJob

from .review_worker import run_review
from .workstation_uploads import copy_upload, save_source

_pairs = TypeAdapter(list[tuple[str, str]])
_slot = BoundedSemaphore(1)


def compare_sources(
    before: UploadFile,
    after: UploadFile,
    pairs: str | None,
    max_size: int,
    saved_report: UploadFile | None = None,
    before_labels: Sequence[UploadFile] = (),
    after_labels: Sequence[UploadFile] = (),
) -> Response:
    try:
        if pairs is not None and len(pairs.encode()) > 65536:
            raise ValueError
        decisions = _pairs.validate_json(pairs, strict=True) if pairs is not None else []
        if any(
            not locator.startswith(("layout:", "page:")) or "\x00" in locator
            for pair in decisions
            for locator in pair
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Supply an array of before/after sheet locator pairs.") from None

    if saved_report is not None and (before_labels or after_labels):
        raise HTTPException(422, "Saved sheet reports supply their own reviewed labels.")

    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A sheet comparison is running. Try again when it finishes.")
    try:
        with TemporaryDirectory(prefix="cad-sheet-match-") as temp:
            work = Path(temp)
            old = save_source(before, work / "before", max_size)
            new = save_source(after, work / "after", max_size)
            paths: dict[str, list[Path]] = {"before": [], "after": []}
            remaining = max_size
            for side, drawing, labels in (
                ("before", old, before_labels),
                ("after", new, after_labels),
            ):
                if labels and drawing.suffix.lower() != ".pdf":
                    raise HTTPException(422, f"Reviewed {side} labels require a {side} PDF.")
                for index, label in enumerate(labels):
                    path = work / f"{side}-label-{index}.json"
                    remaining -= copy_upload(
                        label,
                        path,
                        remaining,
                        "Reviewed label files exceed the combined upload limit.",
                    )
                    paths[side].append(path)
            saved = None
            if saved_report is not None:
                saved = work / "saved.json"
                copy_upload(saved_report, saved, max_size)
            request = SheetRequest(
                before=old,
                after=new,
                before_labels=tuple(paths["before"]),
                after_labels=tuple(paths["after"]),
                resume=saved,
                pairs=tuple(decisions) if pairs is not None else None,
            )
            run_review(
                work,
                ReviewJob(request=request),
                timeout=180,
                stopped="Sheet comparison stopped before producing a report.",
                expired="Sheet comparison timed out. Try smaller sheet sets.",
            )
            return Response((work / "report.json").read_bytes(), media_type="application/json")
    except ReviewError as exc:
        if exc.reason == "sheet" and str(exc):
            raise HTTPException(422, str(exc)) from None
        if saved_report is not None:
            raise HTTPException(422, "Check the saved report and both original drawings.") from None
        if before_labels or after_labels:
            raise HTTPException(
                422, "Check both drawings and their reviewed label JSON files."
            ) from None
        raise HTTPException(
            422, "Could not read the sheet sets. Check that both drawings open."
        ) from None
    except ValueError:
        raise HTTPException(422, "Check the reviewed sheet labels and pairs.") from None
    finally:
        _slot.release()
