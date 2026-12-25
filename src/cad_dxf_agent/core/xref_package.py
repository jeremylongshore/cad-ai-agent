"""Portable reference evidence and an exact, bounded inventory of native DXFs."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from pydantic import Field, PositiveInt

from ..models.xrefs import Record, ReferenceReport
from .review import MAX_EVIDENCE, ReviewError, check_files
from .xref_files import MAX_TOTAL, FileIndex

MANIFEST = "drawing-set.json"


class DrawingSet(Record):
    kind: Literal["dxf_drawing_set"]
    version: Literal[1]
    sizes: dict[str, PositiveInt]
    links: ReferenceReport
    remaps: tuple[tuple[str, str], ...] = Field(max_length=256)


def _portable(name: str) -> None:
    for part in name.split("/"):
        if (
            part.endswith((".", " "))
            or any(c in part for c in '<>"|?*')
            or PureWindowsPath(part).is_reserved()
        ):
            raise ValueError("A drawing name is unsafe on another workstation.")


def read_manifest(files: FileIndex, root: Path | None) -> DrawingSet | None:
    bundle = files.archive
    if bundle is not None:
        if MANIFEST not in bundle.namelist():
            return None
        info = bundle.getinfo(MANIFEST)
        if info.file_size > MAX_EVIDENCE or info.flag_bits & 1:
            raise ValueError("Invalid drawing-set manifest.")
        raw = bundle.read(info)
    else:
        if root is None:
            return None
        local = root.resolve(strict=True) / MANIFEST
        if local.is_symlink():
            raise ValueError("Unsafe drawing-set manifest.")
        if not local.exists():
            return None
        check_files(local)
        with local.open("rb") as stream:
            raw = stream.read(MAX_EVIDENCE + 1)
    manifest = DrawingSet.model_validate_json(raw, strict=True)
    # Require the canonical v1 representation, rejecting duplicate keys or hidden fields.
    if manifest.model_dump_json().encode() != raw:
        raise ValueError("Drawing-set manifest is not canonical.")
    missing = sorted(manifest.sizes.keys() - files.entries.keys())
    if missing:
        names = ", ".join(missing)
        raise ReviewError("drawing_set", f"Missing drawing files ({len(missing)}): {names}")
    expected = {MANIFEST, *manifest.sizes}
    if bundle and (len(bundle.filelist) != len(expected) or set(bundle.namelist()) != expected):
        raise ReviewError("drawing_set", "Unexpected or duplicate file in the drawing set.")
    if set(files.entries) != set(manifest.sizes) or manifest.links.coverage != "complete":
        raise ValueError("Drawing-set coverage or inventory is incomplete.")
    for name, size in manifest.sizes.items():
        _portable(name)
        entry = files.entries[name]
        if (entry.lstat().st_size if isinstance(entry, Path) else entry.file_size) != size:
            raise ReviewError("drawing_set", f"Changed drawing file: {name}")
    return manifest


def write_member(bundle: ZipFile, name: str, data: bytes) -> None:
    _portable(name)
    bundle.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)


def checked_data(files: FileIndex, path: str, digest: str) -> bytes:
    data = files.read(path)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ReviewError("changed", "A drawing changed after reference review.")
    return data


@contextmanager
def stage_set(files: FileIndex, report: ReferenceReport, output: Path) -> Iterator[Path]:
    if report.coverage != "complete":
        raise ValueError("Resolve all reference gaps before packaging.")
    included = {source.path for source in report.drawings}
    # A suppressed overlay can point to an indexed file which was never opened.
    # Don't publish that file or claim it is present in the recipient's inventory.
    edges = tuple(
        edge.model_copy(update={"target": None, "remapped": False})
        if edge.status == "nested_overlay" and edge.target not in included
        else edge
        for edge in report.references
    )
    remaps = tuple(
        dict.fromkeys(
            (edge.recorded_path, edge.target)
            for edge in edges
            if edge.remapped and edge.target is not None
        )
    )
    links = report.model_copy(update={"references": edges})
    sizes: dict[str, int] = {}
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "delivery.zip"
        with ZipFile(staged, "x") as bundle:
            for item in links.drawings:
                data = checked_data(files, item.path, item.sha256)
                sizes[item.path] = len(data)
                write_member(bundle, item.path, data)
            manifest = DrawingSet(
                kind="dxf_drawing_set", version=1, sizes=sizes, links=links, remaps=remaps
            )
            write_member(bundle, MANIFEST, manifest.model_dump_json().encode())
        check_files(staged, limit=MAX_TOTAL)
        yield staged
