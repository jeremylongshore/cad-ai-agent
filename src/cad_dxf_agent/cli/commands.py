"""Command handlers for the cad-revision CLI — one function per subcommand."""

from __future__ import annotations

import math
import sys
from argparse import Namespace
from pathlib import Path

import ezdxf

from ..core.comparison.alignment import align_sources
from ..core.comparison.applier import RevisionApplier, revision_dimensions
from ..core.comparison.approval import approve_all_pending, build_initial_approvals
from ..core.comparison.bundle import export_bundle
from ..core.comparison.changelog import generate_changelog
from ..core.comparison.engine import ComparisonEngine
from ..core.comparison.revision_ops import comparison_result_to_ops
from ..core.comparison.verification import verification_error, verify_annotations
from ..core.comparison_sources import source_hashes
from ..core.profiles import load_profile
from ..core.save_as import check_save_path, staged_save
from ..models.comparison_schema import (
    AlignmentConfig,
    ApplyResult,
    ComparisonConfig,
    ComparisonResult,
    RevisionReviewer,
)
from . import REVIEW_TOLERANCE, formatters
from .control_points import parse_control_points as _parse_control_points


def _validate_inputs(master: str, revision: str) -> tuple[Path, Path]:
    """Validate that both input files exist, raising FileNotFoundError if not."""
    mp = Path(master)
    rp = Path(revision)
    if not mp.exists():
        raise FileNotFoundError(f"Master DXF not found: {mp}")
    if not rp.exists():
        raise FileNotFoundError(f"Revision DXF not found: {rp}")
    return mp, rp


def _compare_with_profile(
    master_path: Path,
    revision_path: Path,
    args: Namespace,
) -> ComparisonResult:
    """Run comparison with profile loaded from CLI args."""
    name = getattr(args, "profile", None)
    profile = load_profile(name) if name else None
    points = _parse_control_points(getattr(args, "control_points", None))
    config = ComparisonConfig(
        profile=profile,
        alignment=AlignmentConfig(
            enabled=bool(points), control_points=points, control_point_units="native"
        ),
    )
    tolerance = getattr(args, "tolerance", None)
    if tolerance is not None:
        if not math.isfinite(tolerance) or tolerance < 0:
            raise ValueError("--tolerance requires a finite, nonnegative number in master units.")
        config.tolerance = tolerance
    elif points:
        config.tolerance = REVIEW_TOLERANCE
    engine = ComparisonEngine()
    return engine.compare(master_path, revision_path, config)


def cmd_diff(args: Namespace) -> int:
    """Compare two DXF files and show changes.

    Exit codes: 0 = no changes, 1 = changes found.
    """
    master_path, revision_path = _validate_inputs(args.master, args.revision)

    result = _compare_with_profile(master_path, revision_path, args)

    if getattr(args, "json", False):
        print(formatters.format_summary_json(result))
    else:
        print(formatters.format_summary(result))

    if getattr(args, "output_dir", None):
        ComparisonEngine().generate_outputs(master_path, revision_path, result, args.output_dir)
        stream = sys.stderr if getattr(args, "json", False) else sys.stdout
        print(f"\nOutputs written to: {args.output_dir}", file=stream)

    return 0 if result.total_changes == 0 else 1


def cmd_align(args: Namespace) -> int:
    """Align two drawings and show transform details.

    Exit codes: 0 = aligned, 1 = alignment failed.
    """
    master_path, revision_path = _validate_inputs(args.master, args.revision)

    control_points = _parse_control_points(getattr(args, "control_points", None))
    config = AlignmentConfig(
        enabled=True,
        confidence_threshold=args.confidence,
        max_residual=args.max_residual,
        control_point_units="native",
        control_points=control_points,
    )

    alignment = align_sources(master_path, revision_path, config)

    if getattr(args, "json", False):
        print(formatters.format_alignment_json(alignment))
    else:
        print(formatters.format_alignment(alignment))
        if alignment.guidance:
            print(f"\nGuidance: {alignment.guidance}")

    return 0 if alignment.confidence > 0 else 1


def cmd_dry_run(args: Namespace) -> int:
    """Show proposed ops without applying.

    Exit codes: 0 = no changes, 1 = changes found.
    """
    master_path, revision_path = _validate_inputs(args.master, args.revision)

    result = _compare_with_profile(master_path, revision_path, args)
    ops = comparison_result_to_ops(result)
    approval_set = build_initial_approvals(ops)

    dimensions = None
    if getattr(args, "dimensions", False):
        hashes = source_hashes(master_path, revision_path, result.source_sha256)
        doc = ezdxf.readfile(master_path)
        report = revision_dimensions(doc, ops, hashes[0])
        trial = approval_set.model_copy(deep=True)
        approve_all_pending(trial)
        rehearsal = RevisionApplier(doc).apply(ops, trial)
        source_hashes(master_path, revision_path, hashes)
        dimensions = (report, rehearsal)

    if getattr(args, "json", False):
        print(formatters.format_dry_run_json(result, ops, approval_set, dimensions))
    else:
        print(formatters.format_dry_run(result, ops, approval_set, dimensions))

    if getattr(args, "output_dir", None):
        ComparisonEngine().generate_outputs(master_path, revision_path, result, args.output_dir)
        stream = sys.stderr if getattr(args, "json", False) else sys.stdout
        print(f"\nOutputs written to: {args.output_dir}", file=stream)

    return 0 if result.total_changes == 0 else 1


def _report_apply_failures(result: ApplyResult) -> None:
    for operation in result.applied:
        if not operation.success:
            print(
                f"Failed {operation.op_type.value} ({operation.op_id}): {operation.error}",
                file=sys.stderr,
            )


def cmd_apply(args: Namespace) -> int:
    """Apply revision changes to master, saving to --output path.

    Exit codes: 0 = no operations applied, 1 = changes applied, 2 = application error.
    """
    master_path, revision_path = _validate_inputs(args.master, args.revision)
    output_path = Path(args.output)
    check_save_path(output_path, master_path, revision_path)

    result = _compare_with_profile(master_path, revision_path, args)
    ops = comparison_result_to_ops(result)

    if not ops:
        print("No changes to apply.")
        return 0

    approval_set = build_initial_approvals(ops)
    if args.approve_all:
        approve_all_pending(approval_set)

    source_hashes(master_path, revision_path, result.source_sha256)
    doc = ezdxf.readfile(str(master_path))
    applier = RevisionApplier(doc)
    apply_result = applier.apply(ops, approval_set)

    if apply_result.failure_count:
        _report_apply_failures(apply_result)
        print(f"Output was not written: {output_path}", file=sys.stderr)
        return 2

    with staged_save(output_path, ".dxf", master_path, revision_path, overwrite=True) as staged:
        doc.saveas(str(staged))
        verification = verify_annotations(staged, ops, apply_result)
        if error := verification_error(verification):
            raise ValueError(error)
        source_hashes(master_path, revision_path, result.source_sha256)

    print(f"Applied {apply_result.success_count} ops, {apply_result.failure_count} failures.")
    for update in apply_result.dimension_updates:
        suffix = "°" if update.measurement_unit == "degrees" else ""
        label = ", ".join(update.labels).replace("%%c", "Ø").replace("%%C", "Ø")
        print(
            f"Verified {update.layout} dimension {update.handle} "
            f"({update.before:g}{suffix} → {update.after:g}{suffix}), label {label}"
        )
    print(f"Output: {output_path}")

    return 1 if apply_result.success_count > 0 else 0


def cmd_bundle(args: Namespace) -> int:
    """Full pipeline: compare, apply, export bundle.

    Exit codes: 0 = no changes, 1 = bundle created, 2 = application error.
    """
    reviewer = None
    label = getattr(args, "reviewer", None)
    if label is not None:
        if not args.approve_all or not label.strip():
            raise ValueError("--reviewer requires a nonempty label and --approve-all.")
        reviewer = RevisionReviewer(source="cli_label", identifier=label.strip())

    master_path, revision_path = _validate_inputs(args.master, args.revision)

    result = _compare_with_profile(master_path, revision_path, args)
    ops = comparison_result_to_ops(result)

    if not ops:
        print("No changes to bundle.")
        return 0

    approval_set = build_initial_approvals(ops)
    if args.approve_all:
        approve_all_pending(approval_set, reviewer=reviewer)

    source_hashes(master_path, revision_path, result.source_sha256)
    doc = ezdxf.readfile(str(master_path))
    applier = RevisionApplier(doc)
    apply_result = applier.apply(ops, approval_set)

    bundle = export_bundle(
        master_path=master_path,
        revision_path=revision_path,
        comparison_result=result,
        apply_result=apply_result,
        ops=ops,
        approval_set=approval_set,
        updated_doc=doc,
        output_dir=args.output_dir,
    )

    print(f"Bundle created: {bundle.bundle_dir}")
    print(f"  Run ID: {bundle.run_id}")
    if bundle.updated_master_path:
        print(f"  Updated master: {bundle.updated_master_path}")
    if partial := bundle.metadata.get("partial_drawing"):
        print(f"  Partial drawing for inspection: {Path(bundle.bundle_dir) / partial}")
    print(f"  Applied: {apply_result.success_count}, Failed: {apply_result.failure_count}")
    if apply_result.failure_count:
        _report_apply_failures(apply_result)
        return 2
    return 1


def cmd_explain(args: Namespace) -> int:
    """Generate and print a human-readable changelog.

    Exit codes: 0 = no changes, 1 = changes found.
    """
    master_path, revision_path = _validate_inputs(args.master, args.revision)

    result = _compare_with_profile(master_path, revision_path, args)
    changelog = generate_changelog(result)

    if getattr(args, "json", False):
        print(changelog.to_json())
    else:
        print(changelog.to_text())

    return 0 if result.total_changes == 0 else 1
