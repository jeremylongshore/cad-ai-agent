"""Run the native sheet parsers in a time-bounded process with disposable inputs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import TypeAdapter

_pairs = TypeAdapter(list[tuple[str, str]])
_slot = BoundedSemaphore(1)


def _save_source(source: UploadFile, directory: Path, max_size: int) -> Path:
    name = (source.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if Path(name).suffix.lower() not in {".pdf", ".dxf"}:
        raise HTTPException(422, "Choose a PDF or DXF for each source.")
    if len(name.encode()) > 255 or any(ord(c) < 32 for c in name):
        raise HTTPException(422, "Source filename is invalid.")
    directory.mkdir()
    path = directory / name
    _copy_upload(source, path, max_size)
    return path


def _copy_upload(source: UploadFile, path: Path, max_size: int) -> None:
    size = 0
    with path.open("xb") as target:
        while chunk := source.file.read(1024 * 1024):
            size += len(chunk)
            if size > max_size:
                raise HTTPException(413, "Each uploaded file must be 25 MiB or smaller.")
            target.write(chunk)


def compare_sources(
    before: UploadFile,
    after: UploadFile,
    pairs: str | None,
    max_size: int,
    saved_report: UploadFile | None = None,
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

    if not _slot.acquire(blocking=False):
        raise HTTPException(429, "A sheet comparison is running. Try again when it finishes.")
    try:
        with TemporaryDirectory(prefix="cad-sheet-match-") as temp:
            work = Path(temp)
            old = _save_source(before, work / "before", max_size)
            new = _save_source(after, work / "after", max_size)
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
            if saved_report is not None:
                saved = work / "saved.json"
                _copy_upload(saved_report, saved, max_size)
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
                raise HTTPException(
                    422, "Could not read the sheet sets. Check that both drawings open."
                )
            return Response(report.read_bytes(), media_type="application/json")
    except subprocess.TimeoutExpired:
        raise HTTPException(503, "Sheet comparison timed out. Try smaller sheet sets.") from None
    finally:
        _slot.release()
