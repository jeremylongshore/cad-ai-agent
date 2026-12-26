"""Export verified model-space quantity highlights from both source DXFs."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import shorten
from threading import Lock
from typing import TYPE_CHECKING

import ezdxf
from ezdxf import bbox
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Insert, LWPolyline, Polyline
from ezdxf.math import BoundingBox

from .image_setup import image_setup
from .takeoff_comparison import (
    IncompleteLinearDelta,
    QuantityDelta,
    QuantitySource,
    RoomReviewSource,
)
from .takeoff_review import (
    QuantityPageIndex,
    QuantityReview,
    ReviewAction,
    reviewed_amounts,
    verified_source_drawings,
)

if TYPE_CHECKING:
    from matplotlib.figure import Figure

# Both output formats use Matplotlib's process-wide rc settings.
_RENDER_LOCK = Lock()


class HighlightRendererUnavailableError(ValueError):
    """The optional drawing dependencies needed for source highlights are missing."""


@contextmanager
def _render_context() -> Iterator[None]:
    try:
        from matplotlib import rc_context

        with _RENDER_LOCK, rc_context({"text.parse_math": False, "text.usetex": False}):
            yield
    except ImportError as exc:
        raise HighlightRendererUnavailableError(
            "Source highlights require the draw extra. " + image_setup("draw")
        ) from exc


@dataclass(frozen=True)
class SourcePreview:
    png: bytes
    location: str
    handles: list[str]


class _SourceCanvas:
    """An original drawing's vector layer and the axes shared by its row pages."""

    def __init__(self, doc: Drawing) -> None:
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.config import (
            BackgroundPolicy,
            ColorPolicy,
            Configuration,
            ImagePolicy,
        )
        from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
        from matplotlib.figure import Figure

        page = Figure(figsize=(11.7, 8.3), facecolor="white")
        ax = page.add_axes((0.1, 0.286, 0.83, 0.50))
        backend = MatplotlibBackend(ax, adjust_figure=False)
        ctx = RenderContext(doc)
        config = Configuration(
            color_policy=ColorPolicy.CUSTOM,
            custom_fg_color="#a8b1b5",
            background_policy=BackgroundPolicy.WHITE,
            image_policy=ImagePolicy.IGNORE,
        )
        Frontend(ctx, backend, config=config).draw_layout(doc.modelspace(), finalize=False)
        self.doc = doc
        self.page = page
        self.ax = ax
        self.backend = backend
        self.context = ctx
        self.highlight_config = config.with_changes(custom_fg_color="#ac300b", min_lineweight=2.5)
        self.background = set(ax.get_children())
        self.data_limits = ax.dataLim.frozen()
        self.x_limits = ax.get_xlim()
        self.y_limits = ax.get_ylim()
        self.ignore_existing_limits = ax.ignore_existing_data_limits

    def clear_row(self) -> None:
        for artist in self.ax.get_children():
            if artist not in self.background:
                artist.remove()
        for label in list(self.page.texts):
            label.remove()
        # Empty and point-only selections derive their zoom from the original view.
        self.ax.dataLim = self.data_limits.frozen()
        self.ax.set_xlim(self.x_limits)
        self.ax.set_ylim(self.y_limits)
        self.ax.ignore_existing_data_limits = self.ignore_existing_limits


def _source_figure(
    canvas: _SourceCanvas,
    source: QuantitySource,
    row: QuantityDelta,
    version: int,
    action: ReviewAction | None,
    *,
    before: bool,
    page_number: int | None = None,
) -> tuple[Figure, str, list[str]]:
    from ezdxf.addons.drawing import Frontend

    doc = canvas.doc
    model = doc.modelspace()
    items = row.before_items if before else row.after_items
    handles = list(dict.fromkeys(h for item in items for h in item.entity_handles))
    missing = []
    if isinstance(row, IncompleteLinearDelta):
        missing = row.before_unmeasured_paths if before else row.after_unmeasured_paths
        handles.extend(path.handle for path in missing)
    invalid_rooms = (
        source.unresolved_boundaries
        if row.category.value == "area" and isinstance(source, RoomReviewSource)
        else []
    )
    handles.extend(boundary.handle for boundary in invalid_rooms)
    entities = []
    markers = []
    extent = BoundingBox()
    for handle in handles:
        entity = doc.entitydb.get(handle)
        if not isinstance(entity, DXFGraphic) or entity.dxf.owner != model.block_record_handle:
            raise ValueError(f"{source.filename}: handle {handle} is unavailable in model space")
        entities.append(entity)
        bounds = bbox.extents([entity])
        if not bounds.has_data and isinstance(entity, (LWPolyline, Polyline)):
            # A collapsed polyline has native vertices even when it has no drawable segments.
            bounds.extend(
                entity.vertices_in_wcs()
                if isinstance(entity, LWPolyline)
                else entity.points_in_wcs()
            )
        if bounds.has_data:
            extent.extend([bounds.extmin, bounds.extmax])
        if isinstance(entity, Insert):
            placements = entity.multi_insert() if entity.mcount > 1 else (entity,)
            for insert in placements:
                anchor = insert.ocs().to_wcs(insert.dxf.insert)
                extent.extend([anchor])
                markers.append((anchor.x, anchor.y))
        elif bounds.has_data and bounds.extmin.xy == bounds.extmax.xy:
            markers.append((bounds.extmin.x, bounds.extmin.y))
        elif not bounds.has_data:
            raise ValueError(f"{source.filename}: cannot locate geometry for handle {handle}")

    page = canvas.page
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
    legend = "Source paths in red" if missing or invalid_rooms else "Contributors in red"
    page.text(0.94, 0.835, f"{legend}  ·  Context in gray", size=9, ha="right")
    ax = canvas.ax
    # Each row starts at the same drawing order, just above the background.
    backend = copy(canvas.backend)
    if entities:
        highlight = Frontend(canvas.context, backend, config=canvas.highlight_config)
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
        location = f"Selected X [{left:.12g}, {right:.12g}]   Y [{bottom:.12g}, {top:.12g}]"
        if (row.category.value == "area" and version >= 5) or (
            row.category.value == "linear" and version >= 4 and extent.size.z > 0
        ):
            location += f"   Z [{extent.extmin.z:.12g}, {extent.extmax.z:.12g}]"
        location += f"   in {source.drawing_unit}"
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
    elif missing:
        kinds = ", ".join(sorted({path.entity_type.value for path in missing}))
        warning = f"Length unavailable. Unmeasured {kinds} handles: {len(missing)}."
        if action and action.note:
            warning += f" {action.note}"
        page.text(0.07, 0.122, shorten(warning, width=110), size=9)
    elif action and action.note:
        page.text(0.07, 0.122, shorten(action.note, width=110), size=9)
    if source.unmeasured_model_entities or source.unsupported_types_in_file:
        page.text(0.94, 0.06, "Excluded types listed in schedule", size=8, ha="right")
    page.text(0.07, 0.085, f"Row     {row.row_id}", family="monospace", size=8)
    page.text(0.07, 0.06, f"SHA-256 {source.sha256}", family="monospace", size=8)
    if page_number is not None:
        page.text(0.94, 0.025, f"Page {page_number}", ha="right", size=8)
    return page, location, handles


def render_row_previews(
    review: QuantityReview, row: QuantityDelta, first: Path, second: Path
) -> tuple[SourcePreview, SourcePreview]:
    """Draw a selected row from the same private DXFs used to verify its schedule."""

    def preview(path: Path, source: QuantitySource, *, before: bool) -> SourcePreview:
        page, location, handles = _source_figure(
            _SourceCanvas(ezdxf.readfile(path)),
            source,
            row,
            review.schedule.version,
            action,
            before=before,
        )
        with BytesIO() as output:
            page.savefig(output, format="png", dpi=140)
            return SourcePreview(output.getvalue(), location, handles)

    action = review.latest().get(row.row_id)
    with _render_context():
        return (
            preview(first, review.schedule.before, before=True),
            preview(second, review.schedule.after, before=False),
        )


def _draw_index(
    pdf, review: QuantityReview, index: QuantityPageIndex, latest: dict[str, ReviewAction]
) -> None:
    from matplotlib.figure import Figure

    rows = index.rows
    per_page = index.rows_per_page
    index_pages = index.index_pages
    schedule = review.schedule
    for sheet in range(index_pages):
        page = Figure(figsize=(11.7, 8.3), facecolor="white")
        page.text(0.07, 0.92, "Quantity change review", size=22, weight="bold")
        page.text(0.07, 0.867, f"Before   {schedule.before.filename[:90]}", size=11)
        page.text(0.07, 0.832, f"After      {schedule.after.filename[:90]}", size=11)
        page.text(
            0.07, 0.77, f"{len(rows)} of {len(schedule.rows)} schedule rows included", size=10
        )
        if rows:
            for x, label in (
                (0.07, "Scope"),
                (0.33, "Row ID"),
                (0.45, "Change"),
                (0.54, "Review"),
                (0.73, "Measured delta"),
                (0.85, "Reviewed delta"),
                (0.94, "Pages"),
            ):
                page.text(
                    x, 0.71, label, size=9, weight="bold", ha="right" if x >= 0.73 else "left"
                )
        else:
            page.text(
                0.07,
                0.69,
                "No measured changes, unresolved quantities, or recorded decisions.",
                size=12,
            )
        start = sheet * per_page
        for i, row in enumerate(rows[start : start + per_page], start):
            y = 0.668 - (i - start) * 0.033
            action = latest.get(row.row_id)
            decision = action.decision if action and action.decision != "reopened" else "pending"
            _, _, reviewed = reviewed_amounts(row, action)
            first = index.before_page(i)
            scope = " ".join(row.scope.split())
            page.text(0.07, y, scope if len(scope) <= 28 else scope[:27] + "…", size=9)
            page.text(0.33, y, row.row_id[:12], family="monospace", size=8)
            page.text(0.45, y, "unresolved" if row.status == "review" else row.status, size=9)
            page.text(0.54, y, decision, size=9)
            page.text(
                0.73,
                y,
                f"{row.delta:+,.2f} {row.unit}" if row.delta is not None else "Unavailable",
                ha="right",
                size=9,
            )
            page.text(
                0.85,
                y,
                f"{reviewed:+,.2f} {row.unit}" if reviewed is not None else "—",
                ha="right",
                size=9,
            )
            page.text(0.94, y, f"{first}–{first + 1}", ha="right", size=9)
        page.text(
            0.07, 0.09, f"Before SHA-256  {schedule.before.sha256}", family="monospace", size=8
        )
        page.text(
            0.07, 0.06, f"After  SHA-256  {schedule.after.sha256}", family="monospace", size=8
        )
        page.text(0.94, 0.025, f"Index {sheet + 1} of {index_pages}", ha="right", size=8)
        pdf.savefig(page)


def export_row_pdf(
    review: QuantityReview, row_id: str, before: Path, after: Path, output: Path
) -> None:
    export_highlight_pdf(review, before, after, output, row_id=row_id)


def export_highlight_pdf(
    review: QuantityReview, before: Path, after: Path, output: Path, *, row_id: str | None = None
) -> None:
    """Export a selected row, or an index and two source pages per changed/reviewed row."""
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    with (
        verified_source_drawings(review, before, after) as (first, second),
        TemporaryDirectory(dir=output.parent) as directory,
    ):
        staging = Path(directory) / "highlight.pdf"
        render_source_highlights(review, first, second, staging, row_id=row_id)
        os.link(staging, output)


def render_source_highlights(
    review: QuantityReview, first: Path, second: Path, staging: Path, *, row_id: str | None = None
) -> None:
    """Render into a private staging file using snapshots from verified_source_drawings."""
    try:
        from matplotlib.backends.backend_pdf import PdfPages
    except ImportError as exc:
        raise ValueError("PDF highlights require the draw extra. " + image_setup("draw")) from exc
    schedule = review.schedule
    latest = review.latest()
    with _render_context(), PdfPages(staging, metadata={"CreationDate": None}) as pdf:
        if row_id is None:
            index = review.page_index()
            _draw_index(pdf, review, index, latest)
            rows = index.rows
        else:
            rows = [review.find_row(row_id)]
        if rows:
            sources = (
                (_SourceCanvas(ezdxf.readfile(first)), schedule.before, True),
                (_SourceCanvas(ezdxf.readfile(second)), schedule.after, False),
            )
            for row in rows:
                for canvas, source, is_before in sources:
                    page, _, _ = _source_figure(
                        canvas,
                        source,
                        row,
                        schedule.version,
                        latest.get(row.row_id),
                        before=is_before,
                        page_number=pdf.get_pagecount() + 1 if row_id is None else None,
                    )
                    pdf.savefig(page)
                    canvas.clear_row()
