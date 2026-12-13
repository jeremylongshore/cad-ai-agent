"""Replay saved PDF quantities against the original sheet and calibration."""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path
from typing import cast

from pydantic import TypeAdapter

from ..core.pdf_measure import (
    UNITS,
    CalibrationSet,
    LengthMeasurement,
    Measurement,
    PathMeasurement,
    Unit,
    measure_area,
    measure_length,
    measure_path,
    open_pdf_page,
    read_evidence_json,
)
from ..core.pdf_measure_highlights import export_review, quantity_label


def cmd_review_pdf(args: Namespace) -> int:
    try:
        saved: Measurement = TypeAdapter(Measurement).validate_python(
            read_evidence_json(args.report)
        )
        with open_pdf_page(args.source, saved.frame.page) as (frame, page):
            if frame != saved.frame:
                raise ValueError(
                    "source revision or displayed page dimensions differ from the report"
                )
            records = CalibrationSet.read(args.calibration, frame).viewports
            actual: Measurement
            if isinstance(saved, LengthMeasurement):
                actual = measure_length(frame, saved.line, records, saved.unit)
            elif isinstance(saved, PathMeasurement):
                actual = measure_path(frame, saved.vertices, records, saved.unit)
            else:
                unit = saved.unit.removesuffix("2")
                if unit not in UNITS or saved.unit != f"{unit}2":
                    raise ValueError(f"unknown area unit {saved.unit!r}")
                actual = measure_area(
                    frame,
                    saved.vertices,
                    records,
                    cast(Unit, unit),
                    openings=[opening.vertices for opening in saved.openings],
                )
            for field, value in actual:
                if value != getattr(saved, field):
                    raise ValueError(f"saved {field} differs from the recalculated evidence")
            if args.pdf:
                export_review(page, actual, Path(args.source).name, args.pdf)
        print(f"Verified {quantity_label(actual)} on page {frame.page}")
        if args.pdf:
            print(f"Saved marked sheet and detail to {args.pdf}")
    except (ValueError, OSError, ImportError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0
