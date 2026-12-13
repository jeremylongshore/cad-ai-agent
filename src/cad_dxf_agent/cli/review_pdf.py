"""Replay saved PDF quantities against the original sheet and calibration."""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

from ..core.pdf_measure import read_measurement, verified_measurement
from ..core.pdf_measure_highlights import export_review, quantity_label


def cmd_review_pdf(args: Namespace) -> int:
    try:
        saved = read_measurement(args.report)
        with verified_measurement(saved, args.source, args.calibration) as (actual, page):
            if args.pdf:
                export_review(page, actual, Path(args.source).name, args.pdf)
        print(f"Verified {quantity_label(actual)} on page {actual.frame.page}")
        if args.pdf:
            print(f"Saved marked sheet and detail to {args.pdf}")
    except (ValueError, OSError, ImportError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0
