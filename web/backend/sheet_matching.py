"""Run the native sheet parsers in a time-bounded process with disposable inputs."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import TypeAdapter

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
            report = work / "report.json"
            args = [
                sys.executable,
                "-m",
                "cad_dxf_agent.cli.analyze",
                "match-sheets",
                str(old),
                str(new),
                "--output",
                str(report),
            ]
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
                    args.extend([f"--{side}-label", str(path)])
            if saved_report is not None:
                saved = work / "saved.json"
                copy_upload(saved_report, saved, max_size)
                args.extend(["--resume", str(saved)])
                if pairs is not None and not decisions:
                    args.append("--clear-pairs")
            for left, right in decisions:
                args.extend(["--pair", left, right])
            # Isolate PDFium from other native renders in the web worker.
            result = subprocess.run(  # noqa: S603 — fixed interpreter/module and prefixed locators
                args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=180, check=False
            )
            if result.returncode not in (0, 2):
                raise HTTPException(503, "Sheet comparison stopped before producing a report.")
            if result.returncode:
                errors = result.stderr.decode(errors="replace").splitlines()
                detail = next(
                    (
                        line.removeprefix("cad-analyze: ")
                        for line in reversed(errors)
                        if line.startswith("cad-analyze: ")
                    ),
                    "",
                )
                if detail.startswith(("unknown sheet in reviewed pair", "reviewed sheet pairs")):
                    raise HTTPException(422, detail)
                if saved_report is not None:
                    if detail.startswith(
                        (
                            "Saved report does not match",
                            "Saved sheet evidence",
                            "Unsupported sheet report version",
                        )
                    ):
                        raise HTTPException(422, detail)
                    raise HTTPException(
                        422,
                        "Check the saved report and both original drawings.",
                    )
                if before_labels or after_labels:
                    if detail in {
                        "reviewed label refers to a missing PDF page",
                        "reviewed label belongs to a different source revision",
                        "label frame dimensions disagree with the displayed PDF page",
                    }:
                        raise HTTPException(422, detail)
                    raise HTTPException(
                        422,
                        "Check both drawings and their reviewed label JSON files.",
                    )
                raise HTTPException(
                    422, "Could not read the sheet sets. Check that both drawings open."
                )
            return Response(report.read_bytes(), media_type="application/json")
    except subprocess.TimeoutExpired:
        raise HTTPException(503, "Sheet comparison timed out. Try smaller sheet sets.") from None
    finally:
        _slot.release()
