"""Rebuild a reviewed delivery against an optional saved working host."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

from ..models.coordination import Digest
from ..models.xrefs import ReferenceReport
from .review import ReviewError, ReviewRequest, check_files, operation
from .xref_files import index_files
from .xref_graph import XrefRequest, package_xrefs, resolve_xrefs
from .xref_package import checked_data, read_manifest, write_member


class DeliveryRequest(ReviewRequest):
    kind: Literal["xref_delivery"] = "xref_delivery"
    source: XrefRequest
    working: Path | None = None
    reviewed_sha256: Digest | None = None


def _replace_host(source: XrefRequest, working: Path, target: Path) -> XrefRequest:
    check_files(working)
    original = resolve_xrefs(source)
    with index_files(None, source.archive, ()) as files:
        manifest = read_manifest(files, None)
        if not manifest:
            raise ValueError("Working revisions require a verified drawing set.")
        with ZipFile(target, "x") as bundle:
            for item in original.drawings:
                data = (
                    working.read_bytes()
                    if item.path == original.host
                    else checked_data(files, item.path, item.sha256)
                )
                write_member(bundle, item.path, data)
    return XrefRequest(archive=target, host=original.host, remaps=manifest.remaps)


@operation
def prepare_delivery(job: DeliveryRequest, work: Path, packet: Path | None) -> ReferenceReport:
    source = job.source
    if job.working:
        source = _replace_host(source, job.working, work / "revised.zip")
    report = resolve_xrefs(source)
    if packet is not None:
        reviewed = (report.model_dump_json(indent=2) + "\n").encode()
        if hashlib.sha256(reviewed).hexdigest() != job.reviewed_sha256:
            raise ReviewError("changed", "Review the current set before publishing.")
        package_xrefs(source, report, packet)
    return report


@operation
def package_working_set(archive: Path, working: Path, output: Path) -> ReferenceReport:
    """Reopen a sealed set and resolve the new host against its original children."""
    from tempfile import TemporaryDirectory

    with TemporaryDirectory(dir=output.parent) as temp:
        request = _replace_host(
            XrefRequest(archive=archive, host=""), working, Path(temp) / "working.zip"
        )
        report = resolve_xrefs(request)
        if report.coverage != "complete":
            gap = next(
                r for r in report.references if r.status not in {"resolved", "nested_overlay"}
            )
            raise ReviewError(
                "drawing_set",
                f"Incomplete drawing set. {gap.parent} [{gap.source.handle}] {gap.status}.",
            )
        package_xrefs(request, report, output)
        return report
