"""Replay saved PDF quantities against the original sheet and calibration."""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

from ..core.pdf_measure import read_measurement, verified_measurement
from ..core.pdf_measure_highlights import export_review, quantity_label


def cmd_review_pdf(args: Namespace) -> int:
    try:
        if args.packet:
            from .engineering_packet import export_packet

            export_packet(
                args.packet, args.source, args.report, args.rules, calibration=args.calibration
            )
            return 0
        if args.rules or args.export_evidence or args.check_evidence:
            from ..core.coordination import pdf_result, verify_pdf_result
            from ..core.sheet_manifest import save_sidecar

            inputs = (args.source, args.calibration, args.report)
            if args.rules:
                from ..core.engineering_rules import evaluate_rules, verify_findings

                if args.pdf:
                    raise ValueError("use --rules with JSON evidence or run --pdf separately")
                report = evaluate_rules(args.rules, pdf_result(*inputs))
                if args.check_evidence:
                    verify_findings(args.check_evidence, report)
                if args.export_evidence:
                    save_sidecar(report, args.export_evidence)
                print(report.model_dump_json(indent=2))
            elif args.export_evidence:
                result = pdf_result(*inputs)
                save_sidecar(result, args.export_evidence)
                print(f"Saved coordination evidence for {result.operation}")
            else:
                result = verify_pdf_result(args.check_evidence, *inputs)
                print(f"Verified coordination evidence for {result.operation}")
            return 0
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
