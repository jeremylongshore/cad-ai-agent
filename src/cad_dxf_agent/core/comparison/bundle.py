"""Bundle export — dry-run outputs and full revision-apply bundles."""

from __future__ import annotations

import importlib.metadata
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import ezdxf

from ...models.comparison_schema import (
    AlignmentResult,
    ApplyResult,
    ApprovalSet,
    ComparePackage,
    ComparisonResult,
    RevisionOp,
    RunBundle,
)
from ..comparison_sources import source_hashes
from ..plan_converter import drawing_digest
from ..save_as import staged_artifacts
from .engine import ComparisonEngine, ComparisonOutputs
from .verification import verify_text_heights

logger = logging.getLogger(__name__)

# Shared engine instance — stateless, safe to reuse.
_engine = ComparisonEngine()


def dry_run(
    master_path: str | Path,
    revision_path: str | Path,
    comparison_result: ComparisonResult,
    output_dir: str | Path,
) -> ComparisonOutputs:
    """Generate overlay + changelog without modifying the master.

    Delegates to ComparisonEngine.generate_outputs() to avoid duplication.
    """
    return _engine.generate_outputs(master_path, revision_path, comparison_result, output_dir)


def export_bundle(
    master_path: str | Path,
    revision_path: str | Path,
    comparison_result: ComparisonResult,
    apply_result: ApplyResult,
    ops: list[RevisionOp],
    approval_set: ApprovalSet,
    updated_doc: ezdxf.document.Drawing,
    output_dir: str | Path,
    alignment_result: AlignmentResult | None = None,
) -> RunBundle:
    """Export a complete revision-apply bundle.

    Creates:
      - master.updated.<run_id>.dxf  (modified master)
      - diff_overlay.dxf             (visual diff)
      - changelog.json / .txt        (change descriptions)
      - apply_result.json            (apply outcome)
      - run_metadata.json            (full run context)

    A failed post-save verification withholds the candidate drawing and updates the
    apply receipt after publishing the diagnostics. Never overwrites the original master file.
    """
    output_dir = Path(output_dir)
    run_id = apply_result.run_id
    now = datetime.now(UTC).isoformat()
    updated_path = None
    partial_path = None
    if apply_result.failure_count:
        outcome = "failed"
        if apply_result.success_count:
            outcome = "partial"
            partial_path = output_dir / f"master.partial.{run_id}.dxf"
    else:
        outcome = "applied" if apply_result.success_count else "no_operations_applied"
        updated_path = output_dir / f"master.updated.{run_id}.dxf"

    drawing_path = partial_path or updated_path
    if drawing_path and drawing_path.parent != output_dir:
        raise ValueError("The run ID must fit in a filename.")

    try:
        pipeline_version = importlib.metadata.version("cad-dxf-agent")
    except importlib.metadata.PackageNotFoundError:
        pipeline_version = "unknown"

    # Write metadata
    metadata = {
        "run_id": run_id,
        "created_at": now,
        "master_path": str(master_path),
        "revision_path": str(revision_path),
        "ops_count": len(ops),
        "approved_count": len(approval_set.approved_op_ids),
        "rejected_count": len(approval_set.rejected_op_ids),
        "review": {
            "schema_version": 1,
            "operations": [op.model_dump(mode="json") for op in ops],
            "approval_set": approval_set.model_dump(mode="json"),
        },
        "apply_outcome": outcome,
        "output_drawing": None,
        "partial_drawing": partial_path.name if partial_path else None,
        "success_count": apply_result.success_count,
        "failure_count": apply_result.failure_count,
        "ezdxf_version": ezdxf.version,
        "pipeline_version": pipeline_version,
    }
    if (
        comparison_result.config.alignment.enabled
        and comparison_result.config.alignment.control_points
    ):
        metadata["comparison_config"] = comparison_result.config.model_dump(mode="json")
    ar = alignment_result or comparison_result.alignment_result
    ar_path = output_dir / "alignment_result.json"
    apply_result_path = output_dir / "apply_result.json"
    receipt = apply_result
    with staged_artifacts(output_dir, Path(master_path), Path(revision_path)) as staging:
        if drawing_path:
            original_filename = updated_doc.filename
            try:
                staged_drawing = staging / drawing_path.name
                updated_doc.saveas(str(staged_drawing))
                verification = verify_text_heights(staged_drawing, ops, apply_result)
                if verification:
                    metadata["text_height_verification"] = verification
                if verification and verification["status"] == "failed":
                    staged_drawing.unlink()
                    drawing_path = updated_path = None
                    receipt = apply_result.model_copy(deep=True)
                    for attempt in receipt.applied:
                        if attempt.success:
                            attempt.success = False
                            attempt.error = f"Drawing withheld. {verification['error']}"
                    metadata.update(
                        apply_outcome="failed",
                        partial_drawing=None,
                        success_count=receipt.success_count,
                        failure_count=receipt.failure_count,
                    )
                else:
                    metadata["output_drawing"] = {
                        "filename": drawing_path.name,
                        "sha256": drawing_digest(staged_drawing),
                    }
            finally:
                updated_doc.filename = original_filename
        outputs = _engine.generate_outputs(master_path, revision_path, comparison_result, staging)
        (staging / apply_result_path.name).write_text(
            receipt.model_dump_json(indent=2), encoding="utf-8"
        )
        if ar is not None:
            (staging / ar_path.name).write_text(ar.model_dump_json(indent=2), encoding="utf-8")

        metadata["master_hash"], metadata["revision_hash"] = source_hashes(
            master_path, revision_path, comparison_result.source_sha256
        )
        (staging / "run_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    if receipt is not apply_result:
        apply_result.applied = receipt.applied
    if drawing_path:
        updated_doc.filename = str(drawing_path)
    changelog_json_path = output_dir / "changelog.json"
    changelog_text_path = output_dir / "changelog.txt"

    return RunBundle(
        run_id=run_id,
        created_at=now,
        master_path=str(master_path),
        revision_path=str(revision_path),
        updated_master_path=str(updated_path) if updated_path else None,
        overlay_path=str(output_dir / outputs.diff_overlay_path.name)
        if outputs.diff_overlay_path
        else None,
        changelog_json_path=str(changelog_json_path),
        changelog_text_path=str(changelog_text_path),
        apply_result_path=str(apply_result_path),
        alignment_result_path=str(ar_path) if ar is not None else None,
        bundle_dir=str(output_dir),
        metadata=metadata,
    )


def export_compare_package(
    master_path: str | Path,
    revision_path: str | Path,
    comparison_result: ComparisonResult,
    output_dir: str | Path,
) -> ComparePackage:
    """Export a compare-only package (no apply step required).

    Writes:
      - changelog.json / .txt
      - diff_overlay.dxf
      - compare_metadata.json

    Returns:
        ComparePackage manifest.
    """
    output_dir = Path(output_dir)
    with staged_artifacts(output_dir, Path(master_path), Path(revision_path)) as staging:
        outputs = _engine.generate_outputs(master_path, revision_path, comparison_result, staging)
        now = datetime.now(UTC).isoformat()

        try:
            pipeline_version = importlib.metadata.version("cad-dxf-agent")
        except importlib.metadata.PackageNotFoundError:
            pipeline_version = "unknown"

        master_hash, revision_hash = source_hashes(
            master_path, revision_path, comparison_result.source_sha256
        )
        metadata = {
            "created_at": now,
            "master_path": str(master_path),
            "revision_path": str(revision_path),
            "total_changes": comparison_result.total_changes,
            "summary": comparison_result.summary,
            "master_hash": master_hash,
            "revision_hash": revision_hash,
            "ezdxf_version": ezdxf.version,
            "pipeline_version": pipeline_version,
        }
        metadata_path = output_dir / "compare_metadata.json"
        (staging / metadata_path.name).write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    changelog_json_path = output_dir / "changelog.json"
    changelog_text_path = output_dir / "changelog.txt"

    return ComparePackage(
        master_path=str(master_path),
        revision_path=str(revision_path),
        overlay_path=str(output_dir / outputs.diff_overlay_path.name)
        if outputs.diff_overlay_path
        else None,
        changelog_json_path=str(changelog_json_path),
        changelog_text_path=str(changelog_text_path),
        metadata_path=str(metadata_path),
        created_at=now,
        total_changes=comparison_result.total_changes,
    )
