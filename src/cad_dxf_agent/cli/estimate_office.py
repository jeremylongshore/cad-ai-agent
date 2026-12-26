"""Common source evidence for estimate deliverables."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.priced_takeoff import Estimate
from ..core.takeoff_comparison import IncompleteLinearDelta, QuantityDelta


def publish_office(
    estimate: Estimate, output: Path, suffix: str, render: Callable[[Estimate, Path], None]
) -> None:
    if output.suffix.lower() != suffix:
        raise ValueError(f"Choose a new {suffix} destination")
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / ("estimate" + suffix)
        render(estimate, staged)
        os.link(staged, output)


def handles(row: QuantityDelta, before: bool) -> str:
    items = row.before_items if before else row.after_items
    ids = dict.fromkeys(h for item in items for h in item.entity_handles)
    if isinstance(row, IncompleteLinearDelta):
        paths = row.before_unmeasured_paths if before else row.after_unmeasured_paths
        ids.update(dict.fromkeys(p.handle for p in paths))
    return ", ".join(ids) or "None recorded"


def exclusions(estimate: Estimate) -> Iterator[tuple[str, str]]:
    schedule = estimate.review.schedule
    for side, source in (("Before", schedule.before), ("After", schedule.after)):
        if source.excluded_paper_entities:
            yield side, f"{source.excluded_paper_entities} paper-space entities outside scope"
        for kind, count in source.unmeasured_model_entities.items():
            yield side, f"{count} unmeasured {kind}"
        for kind in source.unsupported_types_in_file:
            yield side, f"Unsupported in file: {kind}"
        for warning in source.room_warnings:
            yield side, warning
    if not estimate.lines:
        yield "Both", "No quantity rows"
