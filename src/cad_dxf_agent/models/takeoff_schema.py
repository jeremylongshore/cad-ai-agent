"""Takeoff report schemas — structured quantity takeoff outputs.

Extends the design_ops TakeoffItem pattern with categorized items,
zone-based area measurements, and linear measurements. Designed for
export to CSV/spreadsheet formats.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from .cad_schema import EntityType


class TakeoffCategory(StrEnum):
    """Category of a takeoff item."""

    SYMBOL = "symbol"
    LINEAR = "linear"
    AREA = "area"
    COUNT = "count"
    TEXT_DERIVED = "text_derived"


class _TakeoffItem(BaseModel):
    """A single takeoff line item with category and evidence."""

    name: str
    category: TakeoffCategory
    quantity: float | None
    unit: str
    source_layer: str | None = None
    zone_id: str | None = None
    entity_handles: list[str] = Field(default_factory=list)
    notes: str = ""


class TakeoffReportItem(_TakeoffItem):
    quantity: float


class UnmeasuredPath(BaseModel):
    handle: str
    entity_type: EntityType
    layer: str


class IncompleteLinearTakeoff(_TakeoffItem):
    category: Literal[TakeoffCategory.LINEAR] = TakeoffCategory.LINEAR
    quantity: None = None
    source_layer: str
    measured_items: list[TakeoffReportItem]
    unmeasured_paths: list[UnmeasuredPath]


TakeoffItem = TakeoffReportItem | IncompleteLinearTakeoff


class TakeoffReport(BaseModel):
    """Aggregate takeoff report with categorized items."""

    items: list[TakeoffItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    total_items: int = 0
    zone_count: int = 0
    entity_count: int = 0

    @property
    def by_category(self) -> dict[str, list[TakeoffItem]]:
        """Group items by category."""
        result: dict[str, list[TakeoffItem]] = {}
        for item in self.items:
            result.setdefault(item.category.value, []).append(item)
        return result

    def to_csv_rows(self) -> list[list[str]]:
        """Export items as CSV rows (header + data)."""
        rows: list[list[str]] = [
            ["Category", "Name", "Quantity", "Unit", "Layer", "Zone", "Notes"],
        ]
        for item in self.items:
            rows.append(
                [
                    item.category.value,
                    item.name,
                    f"{item.quantity:.2f}" if item.quantity is not None else "",
                    item.unit,
                    item.source_layer or "",
                    item.zone_id or "",
                    item.notes,
                ]
            )
        return rows
