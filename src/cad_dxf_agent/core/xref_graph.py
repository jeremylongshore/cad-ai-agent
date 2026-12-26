"""Read-only external reference traversal with path-local cycle detection."""

from __future__ import annotations

import hashlib
import math
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import ezdxf
from ezdxf.document import Drawing as Document
from ezdxf.entities import Insert
from ezdxf.layouts import BaseLayout
from ezdxf.math import Matrix44, Vec3
from pydantic import Field

from ..models.cad_schema import DrawingUnit
from ..models.coordination import DxfSource, Insertion, Row
from ..models.xrefs import Drawing, Reference, ReferenceReport, Status
from .review import MAX_EVIDENCE, ReviewError, ReviewRequest, operation
from .units import conversion_factor, drawing_unit_from_document
from .xref_files import FileIndex, Lookup, index_files
from .xref_package import read_manifest, stage_set

MAX_DEPTH = 32
MAX_INSERTS = 100_000
MAX_REFERENCES = 10_000


class XrefRequest(ReviewRequest):
    kind: Literal["xrefs"] = "xrefs"
    host: str = Field(max_length=1024)
    root: Path | None = None
    archive: Path | None = None
    remaps: tuple[tuple[str, str], ...] = Field(default=(), max_length=256)
    unloaded: tuple[tuple[str, str], ...] = Field(default=(), max_length=256)


@dataclass(frozen=True)
class _Source:
    drawing: Drawing
    document: Document
    units: DrawingUnit


@dataclass(frozen=True)
class Placement:
    source: _Source
    ancestry: tuple[str, ...]
    host_layout: str
    layout: str
    transform: Matrix44
    instance: tuple[Insertion, ...] = ()
    blocks: tuple[str, ...] = ()


def _rows(matrix: Matrix44) -> tuple[Row, Row, Row]:
    # ezdxf multiplies row vectors. Expose ordinary affine rows for evidence.
    def row(index: int) -> Row:
        return (matrix[0, index], matrix[1, index], matrix[2, index], matrix[3, index])

    return row(0), row(1), row(2)


def _cells(insert: Insert, remaining: int):
    dxf = insert.dxf
    rows = dxf.row_count if dxf.row_spacing else 1
    columns = dxf.column_count if dxf.column_spacing else 1
    if rows < 1 or columns < 1 or rows * columns > remaining:
        raise ReviewError("limit", "Drawing set exceeds the INSERT expansion limit.")
    for row in range(rows):
        for col in range(columns):
            offset = Vec3(col * dxf.column_spacing, row * dxf.row_spacing, 0)
            yield row, col, dxf.insert + offset.rotate_deg(dxf.rotation)


def _matrix(insert: Insert, point: Vec3, base: Vec3, parent: Matrix44) -> Matrix44:
    # Replace the placeholder BLOCK origin with the actual child's $INSBASE.
    # The INSERT already carries the physical unit scale. Never apply it twice.
    matrix = insert.matrix44()
    origin = insert.ocs().to_wcs(point) - matrix.transform_direction(base)
    matrix.set_row(3, origin.xyz)
    return matrix @ parent


Visitor = Callable[[Placement, BaseLayout], None]


class _Graph:
    def __init__(self, files: FileIndex, request: XrefRequest, visitor: Visitor | None):
        self.visitor = visitor
        self.files = files
        self.sources: dict[str, _Source] = {}
        self.failed: set[str] = set()
        self.edges: list[Reference] = []
        self.gaps: dict[str, list[int]] = defaultdict(list)
        self.remaining = MAX_INSERTS
        self.inserts: dict[BaseLayout, tuple[Insert, ...]] = {}
        self.evidence_bytes = 0
        self.unloaded: set[tuple[str, str]] = set()
        for parent, block in request.unloaded:
            name = files.lookup("", parent).path
            if not name or not block:
                raise ValueError("Unloaded references require a known parent drawing and block.")
            self.unloaded.add((name, block.lower()))
        self.seen_unloaded: set[tuple[str, str]] = set()

    def load(self, path: str) -> _Source | None:
        if path in self.failed:
            return None
        if path not in self.sources:
            try:
                data = self.files.read(path)
                with TemporaryDirectory() as directory:
                    snapshot = Path(directory) / "drawing.dxf"
                    snapshot.write_bytes(data)
                    doc = ezdxf.readfile(snapshot)
                units = drawing_unit_from_document(doc)
                drawing = Drawing(
                    path=path,
                    sha256=hashlib.sha256(data).hexdigest(),
                    units=units.name.lower(),
                    base_point=Vec3(doc.header.get("$INSBASE", (0, 0, 0))).xyz,
                )
            except ReviewError:
                raise
            except (
                OSError,
                ValueError,
                TypeError,
                IndexError,
                KeyError,
                ezdxf.DXFError,
                ArithmeticError,
                AttributeError,
            ):
                self.failed.add(path)
                return None
            self.sources[path] = _Source(drawing, doc, units)
        return self.sources[path]

    def walk(self, frame: Placement, space: BaseLayout) -> None:
        if self.visitor is not None:
            self.visitor(frame, space)
        # Avoid rescanning a whole drawing's geometry for every repeated placement.
        if space not in self.inserts:
            self.inserts[space] = tuple(e for e in space if isinstance(e, Insert))
        for entity in self.inserts[space]:
            for row, column, point in _cells(entity, self.remaining):
                self.remaining -= 1
                if self.remaining < 0:
                    raise ReviewError("limit", "Drawing set exceeds the INSERT expansion limit.")
                self.visit(frame, entity, row, column, point)

    def visit(self, frame: Placement, insert: Insert, row: int, column: int, point: Vec3) -> None:
        source = frame.source.drawing
        dxf = insert.dxf
        cell = Insertion(parent_sha256=source.sha256, handle=dxf.handle, row=row, column=column)
        path = (*frame.instance, cell)
        block = insert.block()
        header = block.block if block is not None else None
        base = Vec3(header.dxf.base_point) if header else Vec3()
        key = dxf.name.lower()
        status: Status
        kind: Literal["attachment", "overlay", "local"] = "local"
        child = None
        lookup = Lookup("missing_definition")
        cycle: tuple[str, ...] = ()
        raw = ""
        expected = None
        transform = None
        block_units = block.block_record.dxf.units if block is not None else 0
        if block is None or header is None:
            status = "missing_definition"
        elif not (header.is_xref or header.is_xref_overlay):
            if key in frame.blocks:
                status = "local_cycle"
                cycle = (*frame.blocks[frame.blocks.index(key) :], key)
            elif len(path) >= MAX_DEPTH:
                status = "depth_limit"
            else:
                local = Placement(
                    frame.source,
                    frame.ancestry,
                    frame.host_layout,
                    frame.layout,
                    _matrix(insert, point, base, frame.transform),
                    path,
                    (*frame.blocks, key),
                )
                self.walk(local, block)
                return
        else:
            kind = "overlay" if header.is_xref_overlay else "attachment"
            raw = header.dxf.get("xref_path", "")
            lookup = self.files.lookup(source.path, raw)
            target = lookup.path
            status = lookup.status
            if (source.path, key) in self.unloaded:
                self.seen_unloaded.add((source.path, key))
                status = "unloaded"
            elif kind == "overlay" and len(frame.ancestry) > 1:
                status = "nested_overlay"
            elif target in frame.ancestry:
                status = "self_reference" if target == source.path else "cycle"
                cycle = (*frame.ancestry[frame.ancestry.index(target) :], target)
            elif len(path) >= MAX_DEPTH:
                status = "depth_limit"
            elif target:
                child = self.load(target)
                if child is None:
                    status = "unreadable"
                elif DrawingUnit.UNITLESS in (frame.source.units, child.units):
                    status = "unknown_units"
                elif block_units and block_units != child.units:
                    status = "unit_conflict"
                else:
                    expected = conversion_factor(child.units, frame.source.units)
                    if child.units != frame.source.units and any(
                        not math.isclose(abs(scale), expected, rel_tol=1e-8)
                        for scale in (dxf.xscale, dxf.yscale, dxf.zscale)
                    ):
                        status = "scale_conflict"
                    else:
                        transform = _matrix(
                            insert, point, Vec3(child.drawing.base_point), frame.transform
                        )
        if len(self.edges) >= MAX_REFERENCES:
            raise ReviewError("limit", "Drawing set exceeds the external reference limit.")
        if status not in ("resolved", "nested_overlay"):
            self.gaps[frame.host_layout].append(len(self.edges))
        self.edges.append(
            Reference(
                parent=source.path,
                host_layout=frame.host_layout,
                source=DxfSource(
                    kind="dxf",
                    source_sha256=source.sha256,
                    layout=frame.layout,
                    handle=dxf.handle,
                    instance_path=frame.instance,
                ),
                instance=path,
                block=dxf.name,
                kind=kind,
                recorded_path=raw,
                status=status,
                target=lookup.path,
                remapped=lookup.remapped,
                cycle=cycle,
                scale=(dxf.xscale, dxf.yscale, dxf.zscale),
                rotation_deg=dxf.rotation,
                insertion=point.xyz,
                extrusion=dxf.extrusion.xyz,
                block_base=base.xyz,
                block_units=block_units,
                expected_unit_scale=expected,
                to_host=_rows(transform) if transform is not None else None,
            )
        )
        self.evidence_bytes += len(self.edges[-1].model_dump_json().encode())
        if self.evidence_bytes > MAX_EVIDENCE:
            raise ReviewError("limit", "Reference report exceeds the evidence limit.")
        if child is not None and transform is not None:
            nested = Placement(
                child,
                (*frame.ancestry, child.drawing.path),
                frame.host_layout,
                "Model",
                transform,
                path,
            )
            self.walk(nested, child.document.modelspace())

    def report(self, host: str) -> ReferenceReport:
        identity = self.files.lookup("", host)
        if not identity.path:
            raise ValueError(f"Host DXF is {identity.status.replace('_', ' ')}.")
        root = self.load(identity.path)
        if root is None:
            raise ValueError("The host DXF is unreadable.")
        for layout in root.document.layouts:
            self.walk(
                Placement(root, (identity.path,), layout.name, layout.name, Matrix44()), layout
            )
        if self.seen_unloaded != self.unloaded:
            raise ValueError("An unloaded block did not match a reachable external reference.")
        return ReferenceReport(
            host=identity.path,
            drawings=tuple(item.drawing for item in self.sources.values()),
            references=tuple(self.edges),
            resolved=sum(e.status == "resolved" for e in self.edges),
            excluded_overlays=sum(e.status == "nested_overlay" for e in self.edges),
            unresolved=sum(map(len, self.gaps.values())),
            coverage="incomplete" if self.gaps else "complete",
            quantity_gaps={name: tuple(ids) for name, ids in self.gaps.items()},
        )


def standalone_gap(doc: Document, digest: str) -> Reference | None:
    """Trace placed INSERTs without granting access to any neighboring files."""
    name = "host.dxf"
    graph = _Graph(FileIndex((), None), XrefRequest(host=name), None)
    units = drawing_unit_from_document(doc)
    host = Drawing(
        path=name,
        sha256=digest,
        units=units.name.lower(),
        base_point=Vec3(doc.header.get("$INSBASE", (0, 0, 0))).xyz,
    )
    source = _Source(host, doc, units)
    for layout in doc.layouts:
        graph.walk(Placement(source, (name,), layout.name, layout.name, Matrix44()), layout)
        if graph.edges:
            return graph.edges[0]
    return None


@operation
def resolve_xrefs(request: XrefRequest, *, visitor: Visitor | None = None) -> ReferenceReport:
    """Resolve only the host's reachable placements within the supplied project."""
    with index_files(request.root, request.archive, request.remaps) as files:
        manifest = read_manifest(files, request.root)
        if manifest:
            if request.remaps and request.remaps != manifest.remaps:
                raise ValueError("Cannot override a packaged path mapping.")
            files.set_remaps(manifest.remaps)
        host = request.host or (manifest.links.host if manifest else "")
        if not host:
            raise ValueError("Supply a host DXF path for an unpackaged drawing set.")
        report = _Graph(files, request, visitor).report(host)
        if manifest and (
            report != manifest.links
            or set(manifest.sizes) != {source.path for source in report.drawings}
        ):
            loaded = {source.path: source.sha256 for source in report.drawings}
            changed = [d.path for d in manifest.links.drawings if loaded.get(d.path) != d.sha256]
            if changed:
                raise ReviewError(
                    "drawing_set", "Changed or unreachable drawings: " + ", ".join(changed)
                )
            raise ReviewError("drawing_set", "The recorded reference placements have changed.")
        if len(report.model_dump_json(indent=2).encode()) + 1 > MAX_EVIDENCE:
            raise ReviewError("limit", "Reference report exceeds the evidence limit.")
        return report


@operation
def package_xrefs(request: XrefRequest, report: ReferenceReport, output: Path) -> None:
    """Check the reviewed bytes again and publish only reachable members."""
    with (
        index_files(request.root, request.archive, request.remaps) as files,
        stage_set(files, report, output) as staged,
    ):
        # Verify the actual outgoing archive independently of the input index.
        resolve_xrefs(XrefRequest(host=report.host, archive=staged))
        os.link(staged, output)
