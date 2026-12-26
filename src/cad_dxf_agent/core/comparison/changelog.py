"""Change log generation — JSON and human-readable output."""

from __future__ import annotations

import math
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from ...models.cad_schema import Point2D
from ...models.comparison_schema import (
    ChangeCategory,
    ComparisonResult,
    EntityChange,
)
from ...otel import get_tracer
from .annotation_width import describe_width
from .appearance import describe_appearance
from .block_references import array_description

# Diff summary warning thresholds
_LARGE_MOVE_THRESHOLD = 10.0
_LOW_CONFIDENCE_THRESHOLD = 0.6
_HIGH_REMOVE_PERCENTAGE = 0.5

tracer = get_tracer(__name__)


class ChangeLogEntry(BaseModel):
    """One entry in the change log."""

    category: str
    entity_type: str
    layer: str
    description: str
    from_point: dict[str, float] | None = None
    to_point: dict[str, float] | None = None
    master_handle: str | None = None
    revision_handle: str | None = None
    confidence: float | None = None


class ChangeLog(BaseModel):
    """Structured change log for a comparison result."""

    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    summary: dict[str, int] = Field(default_factory=dict)
    entries: list[ChangeLogEntry] = Field(default_factory=list)

    def to_json(self, indent: int = 2) -> str:
        """Serialize to JSON string."""
        return self.model_dump_json(indent=indent)

    def to_text(self) -> str:
        """Generate human-readable change log."""
        lines: list[str] = []
        lines.append("=" * 60)
        lines.append("CHANGE LOG")
        lines.append(f"Generated: {self.generated_at}")
        lines.append("=" * 60)
        lines.append("")

        # Summary
        lines.append("SUMMARY")
        lines.append("-" * 30)
        for category, count in self.summary.items():
            if count > 0:
                lines.append(f"  {category.upper():12s}: {count}")
        lines.append("")

        # Group entries by category
        by_category: dict[str, list[ChangeLogEntry]] = {}
        for entry in self.entries:
            by_category.setdefault(entry.category, []).append(entry)

        for category in ("added", "removed", "modified", "moved"):
            entries = by_category.get(category, [])
            if not entries:
                continue
            lines.append(f"{category.upper()} ({len(entries)})")
            lines.append("-" * 30)
            for entry in entries:
                lines.append(f"  - {entry.description}")
            lines.append("")

        return "\n".join(lines)


def generate_changelog(result: ComparisonResult) -> ChangeLog:
    """Build a ChangeLog from a ComparisonResult.

    Args:
        result: The classified comparison result.

    Returns:
        ChangeLog with entries for every non-unchanged change.
    """
    with tracer.start_as_current_span("cad.compare.generate_changelog") as span:
        entries: list[ChangeLogEntry] = []

        for change in result.changes:
            if change.category == ChangeCategory.UNCHANGED:
                continue
            entry = _build_entry(change)
            entries.append(entry)

        span.set_attribute("cad.compare.entries_count", len(entries))

        return ChangeLog(
            summary=result.summary,
            entries=entries,
        )


def _changelog_point(point: Point2D) -> dict[str, float]:
    coords = {"x": round(point.x, 4), "y": round(point.y, 4)}
    if point.z is not None:
        coords["z"] = round(point.z, 4)
    return coords


def _build_entry(change: EntityChange) -> ChangeLogEntry:
    """Build a single change log entry."""
    snap = change.revision_snapshot or change.master_snapshot
    entity_type = snap.entity_type.value if snap else "UNKNOWN"
    layer = snap.layer if snap else "UNKNOWN"

    from_point = None
    to_point = None

    if change.category == ChangeCategory.ADDED:
        assert change.revision_snapshot is not None
        c = change.revision_snapshot.centroid
        to_point = _changelog_point(c)
        desc = _describe_added(change)

    elif change.category == ChangeCategory.REMOVED:
        assert change.master_snapshot is not None
        c = change.master_snapshot.centroid
        from_point = _changelog_point(c)
        desc = _describe_removed(change)

    elif change.category == ChangeCategory.MOVED:
        assert change.master_snapshot is not None
        assert change.revision_snapshot is not None
        mc = change.master_snapshot.centroid
        rc = change.revision_snapshot.centroid
        from_point = _changelog_point(mc)
        to_point = _changelog_point(rc)
        desc = _describe_moved(change)

    elif change.category == ChangeCategory.MODIFIED:
        assert change.master_snapshot is not None
        mc = change.master_snapshot.centroid
        from_point = _changelog_point(mc)
        desc = _describe_modified(change)

    else:
        desc = f"{entity_type} on {layer}: unknown change"

    return ChangeLogEntry(
        category=change.category.value,
        entity_type=entity_type,
        layer=layer,
        description=desc,
        from_point=from_point,
        to_point=to_point,
        master_handle=change.master_snapshot.handle if change.master_snapshot else None,
        revision_handle=change.revision_snapshot.handle if change.revision_snapshot else None,
        confidence=change.confidence if change.confidence < 1.0 else None,
    )


def _describe_added(change: EntityChange) -> str:
    snap = change.revision_snapshot
    assert snap is not None
    c = snap.centroid
    base = f"{snap.entity_type.value} added on layer {snap.layer} at ({c.x:.1f}, {c.y:.1f})"
    if snap.text_content:
        base += f' — text: "{snap.text_content}"'
    if snap.block_name:
        base += f" — block: {snap.block_name}"
    return base


def _describe_removed(change: EntityChange) -> str:
    snap = change.master_snapshot
    assert snap is not None
    c = snap.centroid
    base = f"{snap.entity_type.value} removed from layer {snap.layer} at ({c.x:.1f}, {c.y:.1f})"
    if snap.text_content:
        base += f' — text: "{snap.text_content}"'
    if snap.block_name:
        base += f" — block: {snap.block_name}"
    return base


def _describe_moved(change: EntityChange) -> str:
    snap = change.master_snapshot
    assert snap is not None
    assert change.displacement is not None
    c = snap.centroid
    dx = change.displacement.x
    dy = change.displacement.y
    dz = change.displacement.z
    origin = f"{c.x:.1f}, {c.y:.1f}"
    offset = f"{dx:+.1f}, {dy:+.1f}"
    if dz:
        if c.z is not None:
            origin += f", {c.z:.1f}"
        offset += f", {dz:+.1f}"
    return f"{snap.entity_type.value} on layer {snap.layer} moved from ({origin}) by ({offset})"


def _describe_modified(change: EntityChange) -> str:
    snap = change.master_snapshot
    assert snap is not None
    c = snap.centroid
    parts = [f"{snap.entity_type.value} on layer {snap.layer} modified at ({c.x:.1f}, {c.y:.1f})"]
    if change.modifications:
        if "appearance" in change.modifications:
            edit = change.modifications["appearance"]
            parts.append(describe_appearance(edit["from"], edit["to"]))
        if "block_array" in change.modifications:
            grid = change.modifications["block_array"]
            parts.append(
                f"array {array_description(grid['from'])} → {array_description(grid['to'])}"
            )
        if "block_definition" in change.modifications:
            parts.append(f"revised block definition {change.modifications['block_definition']}")
        if width := change.modifications.get("annotation_width"):
            parts.append(describe_width(width["from"], width["to"]))
        if "mtext_formatting" in change.modifications:
            parts.append(change.modifications["mtext_formatting"])
        if "text_content" in change.modifications:
            tc = change.modifications["text_content"]
            parts.append(f'text: "{tc["from"]}" → "{tc["to"]}"')
        if "point_count" in change.modifications:
            pc = change.modifications["point_count"]
            parts.append(f"points: {pc['from']} → {pc['to']}")
        if "radius" in change.modifications:
            r = change.modifications["radius"]
            parts.append(f"radius: {r['from']} → {r['to']}")
        if "vertex_shape" in change.modifications:
            parts.append("polyline segment width or curvature changed")
        for key in (
            "closed",
            "default_start_width",
            "default_end_width",
            "polyline_mode",
            "const_width",
            "polyline_plane",
            "arc_plane",
            "circle_plane",
            "text_height",
            "text_rotation",
            "insert_rotation",
            "ratio",
            "major_axis",
            "extrusion",
            "thickness",
            "start_angle",
            "end_angle",
            "start_param",
            "end_param",
        ):
            if key in change.modifications:
                edit = change.modifications[key]
                parts.append(f"{key.replace('_', ' ')}: {edit['from']} → {edit['to']}")
    return " — ".join(parts)


class DiffSummary(BaseModel):
    """Human-readable summary of a comparison result with warnings."""

    headline: str = Field(description="e.g. '12 changes: 3 added, 2 removed, 4 modified, 3 moved'")
    warnings: list[str] = Field(default_factory=list)
    by_layer: dict[str, dict[str, int]] = Field(
        default_factory=dict,
        description="Change counts grouped by layer, e.g. {'STRUCT': {'added': 2, 'moved': 1}}",
    )


def generate_summary(result: ComparisonResult) -> DiffSummary:
    """Build a human-readable summary with warnings from a ComparisonResult."""
    # Build headline
    parts = []
    for cat in ("added", "removed", "modified", "moved"):
        count = result.summary.get(cat, 0)
        if count > 0:
            parts.append(f"{count} {cat}")

    total = result.total_changes
    headline = (
        f"{total} change{'s' if total != 1 else ''}: {', '.join(parts)}"
        if parts
        else "No changes detected"
    )

    # Build by_layer
    by_layer: dict[str, dict[str, int]] = {}
    for change in result.changes:
        if change.category.value == "unchanged":
            continue
        snap = change.revision_snapshot or change.master_snapshot
        if snap is None:
            continue
        layer = snap.layer
        cat = change.category.value
        if layer not in by_layer:
            by_layer[layer] = {}
        by_layer[layer][cat] = by_layer[layer].get(cat, 0) + 1

    # Generate warnings
    warnings: list[str] = []

    # Large moves
    large_moves = 0
    for change in result.changes:
        if change.displacement is not None:
            dist = math.hypot(
                change.displacement.x, change.displacement.y, change.displacement.z or 0.0
            )
            if dist > _LARGE_MOVE_THRESHOLD:
                large_moves += 1
    if large_moves > 0:
        noun = "entities" if large_moves != 1 else "entity"
        warnings.append(f"{large_moves} {noun} moved >{_LARGE_MOVE_THRESHOLD:.0f} units")

    # Low-confidence matches
    low_conf = sum(
        1
        for c in result.changes
        if c.confidence < _LOW_CONFIDENCE_THRESHOLD
        and c.category.value not in ("added", "removed", "unchanged")
    )
    if low_conf > 0:
        pl = "es" if low_conf != 1 else ""
        warnings.append(f"{low_conf} low-confidence match{pl} (<{_LOW_CONFIDENCE_THRESHOLD})")

    # High remove count
    master_total = (
        result.summary.get("removed", 0)
        + result.summary.get("moved", 0)
        + result.summary.get("modified", 0)
        + result.summary.get("unchanged", 0)
    )
    if master_total > 0:
        remove_pct = result.summary.get("removed", 0) / master_total
        if remove_pct > _HIGH_REMOVE_PERCENTAGE:
            warnings.append(
                f"{result.summary['removed']} entities removed (>{remove_pct:.0%} of master)"
            )

    return DiffSummary(headline=headline, warnings=warnings, by_layer=by_layer)
