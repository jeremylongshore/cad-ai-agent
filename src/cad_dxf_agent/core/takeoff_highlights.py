"""Produce a two-page model-space PDF for one reviewed DXF quantity."""

from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import shorten

import ezdxf
from ezdxf import bbox
from ezdxf.entities import DXFGraphic, Insert
from ezdxf.math import BoundingBox

from .sheet_manifest import drawing_snapshot
from .takeoff_comparison import QuantityDelta, QuantitySource, compare_takeoff
from .takeoff_review import QuantityReview, reviewed_amounts, schedule_digest


def _draw_source(
    pdf, path, source: QuantitySource, row: QuantityDelta, review: QuantityReview, *, before: bool
) -> None:
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import (
        BackgroundPolicy,
        ColorPolicy,
        Configuration,
        ImagePolicy,
    )
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from matplotlib.figure import Figure

    doc = ezdxf.readfile(path)
    model = doc.modelspace()
    items = row.before_items if before else row.after_items
    handles = list(dict.fromkeys(h for item in items for h in item.entity_handles))
    entities = []
    markers = []
    extent = BoundingBox()
    for handle in handles:
        entity = doc.entitydb.get(handle)
        if not isinstance(entity, DXFGraphic) or entity.dxf.owner != model.block_record_handle:
            raise ValueError(f"{source.filename}: handle {handle} is unavailable in model space")
        entities.append(entity)
        bounds = bbox.extents([entity])
        if bounds.has_data:
            extent.extend([bounds.extmin, bounds.extmax])
        if isinstance(entity, Insert):
            placements = entity.multi_insert() if entity.mcount > 1 else (entity,)
            for insert in placements:
                anchor = insert.ocs().to_wcs(insert.dxf.insert)
                extent.extend([anchor])
                markers.append((anchor.x, anchor.y))
        elif not bounds.has_data:
            raise ValueError(f"{source.filename}: cannot locate geometry for handle {handle}")

    page = Figure(figsize=(11.7, 8.3), facecolor="white")
    side = "Before" if before else "After"
    quantity = row.before if before else row.after
    amount = "Unavailable" if quantity is None else f"{quantity:,.2f} {row.unit}"
    page.text(0.07, 0.94, f"{side}   /   {source.filename[:85]}", size=13, color="#384553")
    page.text(
        0.07,
        0.875,
        row.scope if len(row.scope) <= 39 else row.scope[:38] + "…",
        size=20,
        weight="bold",
    )
    page.text(0.94, 0.875, amount, size=18, ha="right")
    page.text(0.94, 0.917, "Measured", size=9, ha="right")
    page.text(
        0.07,
        0.835,
        f"{source.layout} space   ·   {row.category.value}   ·   {len(handles)} handles",
        size=10,
    )
    page.text(0.94, 0.835, "Contributors in red  ·  Context in gray", size=9, ha="right")
    ax = page.add_axes((0.1, 0.286, 0.83, 0.50))
    backend = MatplotlibBackend(ax, adjust_figure=False)
    ctx = RenderContext(doc)
    config = Configuration(
        color_policy=ColorPolicy.CUSTOM,
        custom_fg_color="#a8b1b5",
        background_policy=BackgroundPolicy.WHITE,
        image_policy=ImagePolicy.IGNORE,
    )
    Frontend(ctx, backend, config=config).draw_layout(model, finalize=False)
    if entities:
        highlight = Frontend(
            ctx, backend, config=config.with_changes(custom_fg_color="#ac300b", min_lineweight=2.5)
        )
        # Quantities include selected entities even if their source layer is hidden.
        highlight.push_property_override_function(
            lambda entity, properties: setattr(properties, "is_visible", True)
        )
        highlight.draw_entities(entities)
    backend.finalize()
    if markers:
        x, y = zip(*markers, strict=True)
        ax.scatter(
            x, y, s=35, facecolors="none", edgecolors="#ac300b", linewidths=1.0, zorder=10**6
        )
    if extent.has_data:
        left, bottom = extent.extmin.x, extent.extmin.y
        right, top = extent.extmax.x, extent.extmax.y
        span = max(right - left, top - bottom)
        if span == 0:
            # A single insertion point has no intrinsic extent. Give it local context.
            span = max(
                min(ax.get_xlim()[1] - ax.get_xlim()[0], ax.get_ylim()[1] - ax.get_ylim()[0])
                * 0.05,
                1.0,
            )
        padding = span * 0.12
        ax.set_xlim(left - padding, right + padding)
        ax.set_ylim(bottom - padding, top + padding)
        location = (
            f"Selected X [{left:.12g}, {right:.12g}]   Y [{bottom:.12g}, {top:.12g}]"
            f"   in {source.drawing_unit}"
        )
    else:
        location = "No contributing geometry recorded on this side."
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_on()
    ax.xaxis.set_visible(True)
    ax.yaxis.set_visible(True)
    ax.tick_params(labelsize=7, colors="#48545c")
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_edgecolor("#bec5c8")
    ax.set_xlabel(f"Model X ({source.drawing_unit})", size=8)
    ax.set_ylabel(f"Model Y ({source.drawing_unit})", size=8)

    page.text(0.07, 0.208, location, size=10, weight="bold")
    shown = ", ".join(handles[:10]) or "none"
    if len(handles) > 10:
        shown += f"  (+{len(handles) - 10} in schedule)"
    page.text(0.07, 0.181, f"Handles: {shown}", size=8)
    action = review.latest().get(row.row_id)
    decision = action.decision if action and action.decision != "reopened" else "pending"
    reviewed_before, reviewed_after, reviewed = reviewed_amounts(row, action)
    approved = reviewed_before if before else reviewed_after
    delta = "unavailable" if row.delta is None else f"{row.delta:+.2f} {row.unit}"
    details = f"Measured delta {delta}   ·   Review: {decision}"
    if reviewed is not None and approved is not None:
        details += (
            f"   ·   Reviewed {side.lower()} {approved:,.2f} {row.unit}"
            f"   ·   Reviewed delta {reviewed:+.2f} {row.unit}"
        )
    if action:
        details += f"   ·   {action.reviewer}"
    page.text(0.07, 0.15, shorten(details, width=115), size=9)
    if row.category.value == "area" and source.room_warnings:
        page.text(
            0.07,
            0.122,
            "Room detection is incomplete on this side. See the schedule warnings.",
            size=9,
        )
    elif action and action.note:
        page.text(0.07, 0.122, shorten(action.note, width=110), size=9)
    if source.unmeasured_model_entities or source.unsupported_types_in_file:
        page.text(0.94, 0.06, "Excluded types listed in schedule", size=8, ha="right")
    page.text(0.07, 0.085, f"Row     {row.row_id}", family="monospace", size=8)
    page.text(0.07, 0.06, f"SHA-256 {source.sha256}", family="monospace", size=8)
    pdf.savefig(page)


def export_row_pdf(
    review: QuantityReview, row_id: str, before: Path, after: Path, output: Path
) -> None:
    try:
        from matplotlib import rc_context
        from matplotlib.backends.backend_pdf import PdfPages
    except ImportError as exc:
        raise ValueError(
            "PDF highlights require the draw extra. Install cad-dxf-agent[draw]."
        ) from exc
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    row = review.find_row(row_id)
    schedule = review.schedule
    with ExitStack() as stack:
        paths = []
        for path, source in ((before, schedule.before), (after, schedule.after)):
            if path.suffix.lower() != ".dxf":
                raise ValueError(f"Expected a DXF for {source.filename}")
            private, digest = stack.enter_context(drawing_snapshot(path))
            if digest != source.sha256:
                raise ValueError(f"{path.name}: source hash differs from the quantity schedule")
            paths.append(private)
        fresh = compare_takeoff(
            paths[0],
            paths[1],
            unit=schedule.unit,
            join_mm=schedule.join_mm,
            version=schedule.version,
        )
        fresh.before.filename, fresh.after.filename = (
            schedule.before.filename,
            schedule.after.filename,
        )
        if schedule_digest(fresh) != review.schedule_sha256:
            raise ValueError("The source drawings do not reproduce the saved quantity schedule")
        staging = Path(stack.enter_context(TemporaryDirectory(dir=output.parent))) / "highlight.pdf"
        with rc_context({"text.parse_math": False, "text.usetex": False}), PdfPages(staging) as pdf:
            _draw_source(pdf, paths[0], schedule.before, row, review, before=True)
            _draw_source(pdf, paths[1], schedule.after, row, review, before=False)
        os.link(staging, output)
