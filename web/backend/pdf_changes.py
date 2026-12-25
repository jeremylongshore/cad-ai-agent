"""Verify both sides of a PDF takeoff comparison in a disposable CLI process."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from pydantic import BaseModel

from cad_dxf_agent.core.pdf_measure import Unit

from .workstation_uploads import copy_upload, save_source


class PdfChangeFiles(BaseModel):
    change_json: str
    csv: str


_slot = BoundedSemaphore(1)


def _comparison_error(stderr: bytes) -> str:
    first = next(
        (
            line.removeprefix("cad-analyze: ")
            for line in stderr.decode(errors="replace").splitlines()
            if line.startswith("cad-analyze: ")
        ),
        "",
    )
    if first == "area and length cannot be compared":
        return "Choose two lengths or two areas for the same scope."
    if first == "saved quantity change differs from the source-verified comparison":
        return (
            "The saved change differs from the quantities verified against the original drawings."
        )
    for side in ("before", "after"):
        if first.startswith(side + ":"):
            return f"Could not verify the {side} trace. Check its PDF, measurement and calibration."
    return (
        "Could not verify the PDF comparison. Check the evidence files and both original drawings."
    )


def compare_uploaded_quantities(
    before: UploadFile,
    after: UploadFile,
    before_calibration: UploadFile,
    after_calibration: UploadFile,
    before_measurement: UploadFile | None,
    after_measurement: UploadFile | None,
    saved_change: UploadFile | None,
    scope: str | None,
    unit: Unit | None,
    decimals: int | None,
    max_size: int,
    *,
    packet: Path | None = None,
    with_manifest: bool = False,
) -> PdfChangeFiles | None:
    if scope and "\x00" in scope:
        raise HTTPException(422, "Scope contains an invalid character.")
    if saved_change is not None:
        if any(
            v is not None for v in (before_measurement, after_measurement, scope, unit, decimals)
        ):
            raise HTTPException(
                422, "Reopen a saved change with the two original PDFs and their full calibrations."
            )
    elif (
        before_measurement is None
        or after_measurement is None
        or not scope
        or not scope.strip()
        or not unit
    ):
        raise HTTPException(422, "Choose both measurements, a scope and an output unit.")
    if not _slot.acquire(blocking=False):
        raise HTTPException(
            429, "A PDF quantity comparison is running. Try again when it finishes."
        )
    try:
        with TemporaryDirectory(prefix="cad-pdf-change-") as temp:
            root = Path(temp)
            old = save_source(before, root / "before", max_size, pdf_only=True)
            new = save_source(after, root / "after", max_size, pdf_only=True)
            old_scale, new_scale = root / "before-scale.json", root / "after-scale.json"
            copy_upload(before_calibration, old_scale, max_size)
            copy_upload(after_calibration, new_scale, max_size)
            if saved_change is not None:
                saved = root / "saved.json"
                copy_upload(saved_change, saved, max_size)
                args = ["review-pdf-change", str(saved)]
            else:
                assert before_measurement is not None and after_measurement is not None
                old_trace, new_trace = root / "before.json", root / "after.json"
                copy_upload(before_measurement, old_trace, max_size)
                copy_upload(after_measurement, new_trace, max_size)
                args = [
                    "compare-pdf-measurements",
                    str(old_trace),
                    str(new_trace),
                    f"--scope={scope}",
                    f"--unit={unit}",
                    f"--decimals={2 if decimals is None else decimals}",
                ]
            csv = root / "change.csv"
            if packet is None:
                args.append("--json")
            elif with_manifest:
                args.append("--with-manifest")
            result = subprocess.run(  # noqa: S603 — fixed CLI and isolated upload paths
                [
                    sys.executable,
                    "-m",
                    "cad_dxf_agent.cli.analyze",
                    *args,
                    "--before-source",
                    str(old),
                    "--after-source",
                    str(new),
                    "--before-calibration",
                    str(old_scale),
                    "--after-calibration",
                    str(new_scale),
                    "--output",
                    str(packet or csv),
                ],
                capture_output=True,
                timeout=180,
                check=False,
            )
            if result.returncode == 2:
                raise HTTPException(422, _comparison_error(result.stderr))
            if result.returncode:
                raise HTTPException(503, "PDF comparison stopped before producing a report.")
            if packet is not None:
                return None
            return PdfChangeFiles(
                change_json=result.stdout.decode("utf-8"), csv=csv.read_bytes().decode("utf-8")
            )
    except subprocess.TimeoutExpired:
        raise HTTPException(503, "PDF comparison timed out. Try smaller source drawings.") from None
    finally:
        _slot.release()
