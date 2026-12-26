"""Replay an issued measurement from both DXFs, independently of the edit client."""

from pathlib import Path

import ezdxf
from ezdxf.entities import Circle, Line, LWPolyline

from ..models.config_schema import RuleConfig
from ..models.dimensions import DimensionReceipt
from .dimension_regeneration import (
    DimensionError,
    affected,
    orphaned_drivers,
    regenerate,
    validate_drivers,
    verify_dimensions,
)
from .dimensions import inspect_dimensions
from .review import same_review
from .sheet_manifest import drawing_snapshot


def _inventory(doc):
    return (
        sorted(
            (layout.name, dim.dxf.handle, dim.dxf.get("geometry", ""))
            for layout in doc.layouts
            for dim in layout.query("DIMENSION")
        ),
        sorted(block.name for block in doc.blocks if block.name.upper().startswith("*D")),
    )


def replay_delivery(
    source: Path, issued: Path, edits: list[str], saved: dict | None
) -> DimensionReceipt:
    """Recover actual changes from native drivers, never run operations from a receipt."""
    with drawing_snapshot(source) as (before, original), drawing_snapshot(issued) as (after, final):
        requested = {h.upper() for h in edits}
        if saved is not None:
            receipt = DimensionReceipt.model_validate(saved)
            if receipt.source_sha256 != original or receipt.output_sha256 != final:
                raise DimensionError("The receipt belongs to a different drawing pair.")
            if requested and requested != set(receipt.drivers):
                raise DimensionError("The selected sources differ from the receipt.")
            requested = set(receipt.drivers)
        doc = ezdxf.readfile(before)
        delivered = ezdxf.readfile(after)
        if doc.units != delivered.units or _inventory(doc) != _inventory(delivered):
            raise DimensionError("Drawing units, native dimensions or graphics blocks changed.")

        # Compare every linked driver, including ones omitted from the receipt.
        # An approved transform may leave a point fixed, so retain those drivers too.
        report = inspect_dimensions(doc, original)
        changes = {}
        paths = {}
        for handle in {h for row in report.dimensions for h in row.sources}:
            old = doc.entitydb.get(handle)
            if not isinstance(old, (Line, Circle, LWPolyline)):
                continue
            new = delivered.entitydb.get(handle)
            if (
                type(old) is not type(new)
                or old.dxf.owner != new.dxf.owner
                or old.dxf.layer != new.dxf.layer
            ):
                raise DimensionError(f"Missing or reassigned dimension source {handle}.")
            vertices_changed = False
            attrs: tuple[str, ...]
            if isinstance(old, LWPolyline) and isinstance(new, LWPolyline):
                attrs = ("flags", "elevation", "extrusion", "const_width")
                paths[handle] = new.get_points()
                vertices_changed = old.get_points() != paths[handle]
            elif isinstance(old, Line):
                attrs = ("start", "end")
            else:
                attrs = ("center", "radius", "extrusion")
            values = {key: getattr(new.dxf, key) for key in attrs}
            if (
                vertices_changed
                or handle in requested
                or any(getattr(old.dxf, k) != v for k, v in values.items())
            ):
                changes[handle] = values
        if not changes or (requested and requested != set(changes)):
            raise DimensionError("Check the complete set of edited dimension sources.")
        report = inspect_dimensions(doc, original, edited=changes)
        rows = affected(report)
        validate_drivers(doc, rows, RuleConfig(), orphaned_drivers(doc, report))
        for handle, values in changes.items():
            entity = doc.entitydb[handle]
            entity.update_dxf_attribs(values)
            if isinstance(entity, LWPolyline):
                entity.set_points(paths[handle])
        updates = regenerate(doc, rows)
        verify_dimensions(after, updates)
        actual = DimensionReceipt(
            source_sha256=original,
            output_sha256=final,
            drivers=sorted(changes),
            dimension_updates=updates,
        )
        if saved is not None and not same_review(saved, actual.model_dump(mode="json")):
            raise DimensionError("Saved dimension receipt differs from the native measurements.")
        return actual
