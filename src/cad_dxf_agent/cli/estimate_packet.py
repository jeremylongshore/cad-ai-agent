"""Offline receipt and replay of priced DXF evidence."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.price_book import PriceBook, PriceMap, read_json
from ..core.priced_takeoff import Estimate, price_takeoff
from ..core.takeoff_review import verified_source_drawings
from .estimate_memo import render_memo
from .estimate_workbook import render_workbook
from .packet import copy_packet_member, publish_packet, read_packet

_GUIDE = b"""IntentCAD   /   Estimate review

Keep the original ZIP. Obtain its SHA-256 separately from the sender.
Run cad-analyze review-estimate bid.zip --sha256 DIGEST before opening files.
To verify quote selection, also supply --book book.json --mapping map.json.

Start in estimate.xlsx, Lines. Follow the source link on a changed row.
Match the full ID in Sources to review.schedule.rows in estimate.json.
Compare the handles on both pages of changes.pdf with before.dxf and after.dxf.
Check the latest decision and any correction before using the quantity.
Follow Quote and Cost to check the dated rate, converted units and allowances.
Round each side to cents at each step. Change is revised minus baseline.
Read Exclusions before quoting a subtotal. A withheld total is not zero.

Edit a copy of memo.docx for correspondence. Return answers to the reviewer.
Reprice a revised review separately. Do not replace files in this archive.
"""
_LIMIT = 256 * 1024 * 1024


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _json(estimate: Estimate) -> bytes:
    return (estimate.model_dump_json(indent=2) + "\n").encode()


def _render(estimate: Estimate, first: Path, second: Path, root: Path) -> list[Path]:
    from ..core.takeoff_highlights import render_source_highlights

    workbook, memo, pdf = root / "estimate.xlsx", root / "memo.docx", root / "changes.pdf"
    render_workbook(estimate, workbook)
    render_memo(estimate, memo)
    render_source_highlights(estimate.review, first, second, pdf)
    return [workbook, memo, pdf]


def _destination(path: Path) -> None:
    if path.suffix.lower() != ".zip":
        raise ValueError("Choose a .zip destination")
    if path.exists():
        raise ValueError(f"Output already exists: {path}")


def export_estimate(estimate: Estimate, first: Path, second: Path, output: Path) -> None:
    _destination(output)
    with TemporaryDirectory(dir=output.parent) as temp:
        files = _render(estimate, first, second, Path(temp))
        members: dict[str, Path | bytes] = {
            "before.dxf": first,
            "after.dxf": second,
            "estimate.json": _json(estimate),
            "README.txt": _GUIDE,
            **{path.name: path for path in files},
        }
        for name, item in members.items():
            if (item.stat().st_size if isinstance(item, Path) else len(item)) > _LIMIT:
                raise ValueError(f"{name} exceeds the 256 MiB estimate member limit")
        publish_packet(output, members, manifest="estimate")


def _reprice(saved: Estimate, book: Path | None, mapping: Path | None) -> Estimate:
    if book and mapping:
        return price_takeoff(
            saved.review,
            PriceBook.model_validate_json(read_json(book)),
            PriceMap.model_validate_json(read_json(mapping)),
            saved.policy,
        )
    # The pinned archive carries selected quotes only. Missing historical rates
    # and the original input hashes can only be checked against the full inputs.
    prices = tuple(dict.fromkeys(line.rate.price for line in saved.lines if line.rate.price))
    selected = PriceBook(version=1, region=saved.region, currency=saved.currency, prices=prices)
    bindings = PriceMap(
        version=1,
        schedule_sha256=saved.review.schedule_sha256,
        rows=tuple(line.rate.binding for line in saved.lines),
    )
    result = price_takeoff(saved.review, selected, bindings, saved.policy)
    lines = []
    for line, original in zip(result.lines, saved.lines, strict=True):
        if line.rate.availability == "missing" and original.rate.availability in {
            "expired",
            "future",
            "gap",
        }:
            rate = line.rate.model_copy(update={"availability": original.rate.availability})
            line = line.model_copy(update={"rate": rate})
        lines.append(line)
    return result.model_copy(
        update={
            "lines": tuple(lines),
            "book_sha256": saved.book_sha256,
            "mapping_sha256": saved.mapping_sha256,
        }
    )


def review_estimate(
    source: Path, sha256: str, book: Path | None, mapping: Path | None, reissue: Path | None
) -> Estimate:
    if bool(book) != bool(mapping):
        raise ValueError("Supply both --book and --mapping for independent price verification")
    if reissue:
        _destination(reissue)
    with TemporaryDirectory(dir=reissue.parent if reissue else None) as temp:
        root = Path(temp)
        packet = root / "source.zip"
        shutil.copyfile(source, packet)
        if digest(packet) != sha256.lower():
            raise ValueError("Estimate ZIP differs from the supplied SHA-256")
        with read_packet(packet, "estimate", require_manifest=True, max_member_bytes=_LIMIT) as z:
            before, after = root / "before.dxf", root / "after.dxf"
            for path in (before, after):
                copy_packet_member(z, path.name, path, max_bytes=_LIMIT)
            data = z.read("estimate.json")
            saved = Estimate.model_validate_json(data)
            with verified_source_drawings(saved.review, before, after) as (first, second):
                fresh = _reprice(saved, book, mapping)
                if data != _json(fresh):
                    raise ValueError("Estimate differs from reproduced quantities, rates or policy")
                if z.read("README.txt") != _GUIDE:
                    raise ValueError("Estimate guide differs")
                if reissue:
                    for path in _render(fresh, first, second, root):
                        with z.open(path.name) as stream:
                            original = hashlib.sha256()
                            while chunk := stream.read(1024 * 1024):
                                original.update(chunk)
                        if original.hexdigest() != digest(path):
                            raise ValueError(
                                f"{path.name} differs on replay. Check edits and renderer versions"
                            )
        if reissue:
            os.link(packet, reissue)
        return fresh
