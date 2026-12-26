"""Readable, plain-text rehearsal for the exact desktop selection."""

from ..models.preview_schema import EditPreview


def describe_review(preview: EditPreview) -> str:
    report = preview.dimension_report
    lines = [preview.summary]
    if not report:
        return preview.summary
    updates = {entry.handle: entry for entry in preview.dimension_updates}
    affected = [row for row in report.dimensions if row.changed_sources]
    others = [row for row in report.dimensions if not row.changed_sources and row.review]
    checks = len(others) + len(report.unassigned_associations)
    lines.append(f"Dimensions · {len(affected)} affected · {checks} other checks")
    for row in affected + others:
        sources = ", ".join(row.sources) or "none"
        lines.append(
            f"\n{row.layout} · {row.kind} {row.handle} · {row.relation} · sources {sources}"
        )
        update = updates.get(row.handle)
        if update:
            units = "°" if update.measurement_unit == "degrees" else " " + report.units
            label = " ".join(update.labels).replace("%%c", "Ø").replace("%%C", "Ø")
            lines.append(
                f"{update.before:.12g}{units} → {update.after:.12g}{units} · Prints “{label}”"
            )
        for warning in row.review:
            if not update or not warning.startswith("Source will change."):
                lines.append(warning)
    for handle in report.unassigned_associations:
        lines.append(f"Unassigned association {handle}")
    return "\n".join(lines)
