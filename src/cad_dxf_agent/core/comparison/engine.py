"""Comparison engine — top-level orchestrator for DXF comparison."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf

from ...models.comparison_schema import ComparisonConfig, ComparisonResult, MatchSummary
from ...otel import get_tracer
from ..comparison_sources import ComparisonSourceChangedError, source_hashes
from ..save_as import staged_artifacts
from ..units import conversion_factor, drawing_unit_from_document, inches_to_drawing_units
from .alignment import align_drawings, apply_alignment
from .block_definitions import identify_block_families, prepare_block_changes
from .canonical import QuantizationConfig, assign_stable_ids, sort_changes, sort_snapshots
from .changelog import ChangeLog, generate_changelog, generate_summary
from .classifier import classify_changes
from .diff_overlay import write_diff_overlay
from .geometry import detect_titleblock_region, extract_snapshots
from .matcher import match_entities

logger = logging.getLogger(__name__)
tracer = get_tracer(__name__)


@dataclass
class ComparisonOutputs:
    """Paths and data produced by the comparison engine."""

    result: ComparisonResult
    changelog: ChangeLog
    diff_overlay_path: Path | None = None
    master_path: Path = field(default_factory=Path)
    revision_path: Path = field(default_factory=Path)


class ComparisonEngine:
    """Orchestrates the full comparison pipeline.

    Usage::

        engine = ComparisonEngine()
        result = engine.compare("master.dxf", "revision.dxf")
        outputs = engine.generate_outputs("master.dxf", "revision.dxf", result, output_dir)
    """

    def compare(
        self,
        master_path: str | Path,
        revision_path: str | Path,
        config: ComparisonConfig | None = None,
    ) -> ComparisonResult:
        """Run the full comparison pipeline: extract → match → classify.

        Args:
            master_path: Path to the master (original) DXF.
            revision_path: Path to the revision (modified) DXF.
            config: Optional comparison configuration.

        Returns:
            ComparisonResult with all classified changes.
        """
        with tracer.start_as_current_span("cad.compare.engine.compare") as span:
            span.set_attribute("cad.compare.master_path", Path(master_path).name)
            span.set_attribute("cad.compare.revision_path", Path(revision_path).name)
            span.set_attribute("cad.compare.ezdxf_version", ezdxf.version)

            config = config or ComparisonConfig()

            profile_warnings: list[str] = []

            source_sha256 = source_hashes(master_path, revision_path)
            master_doc = ezdxf.readfile(master_path)
            revision_doc = ezdxf.readfile(revision_path)
            master_unit = drawing_unit_from_document(master_doc)
            revision_unit = drawing_unit_from_document(revision_doc)
            unit_scale = conversion_factor(revision_unit, master_unit)

            if master_unit.value == 0 and revision_unit.value == 0:
                profile_warnings.append(
                    "Both drawings have unitless $INSUNITS; comparing raw coordinates and "
                    "interpreting configured tolerances as drawing units."
                )

            # Canonical identity uses physical-inch defaults expressed in the
            # master drawing's native coordinates. Match/classification config
            # remains explicitly defined in master drawing units.
            native_per_inch = inches_to_drawing_units(master_unit)
            quantization = QuantizationConfig(
                near_vertex_epsilon=0.0001 * native_per_inch,
                spatial_bin_size=0.25 * native_per_inch,
            )
            if master_unit.name != revision_unit.name:
                profile_warnings.append(
                    "Converted revision coordinates from "
                    f"{revision_unit.name.lower()} to {master_unit.name.lower()} "
                    f"(factor {unit_scale:.12g})."
                )

            # Auto-detect titleblock region once from master, apply to both
            if config.profile and not config.profile.exclude_regions:
                logger.info("Extracting raw master snapshots for titleblock detection")
                raw_master = extract_snapshots(master_path, _document=master_doc)
                detected = detect_titleblock_region(raw_master)
                if detected is not None:
                    logger.info("Auto-detected titleblock region: %s", detected)
                    config = config.model_copy(
                        update={
                            "profile": config.profile.model_copy(
                                update={"exclude_regions": [detected]}
                            )
                        }
                    )

            logger.info("Extracting geometry from master: %s", Path(master_path).name)
            master_snaps = extract_snapshots(
                master_path,
                config,
                _profile_warnings=profile_warnings,
                _source="master",
                _document=master_doc,
            )

            logger.info("Extracting geometry from revision: %s", Path(revision_path).name)
            revision_snaps = extract_snapshots(
                revision_path,
                config,
                _profile_warnings=profile_warnings,
                _source="revision",
                _document=revision_doc,
                unit_scale=unit_scale,
            )

            # Canonical model: assign stable IDs and sort deterministically
            if config.use_canonical:
                span.set_attribute("cad.compare.canonical", True)
                logger.info("Applying canonical model (stable IDs + deterministic sort)")
                master_snaps = assign_stable_ids(master_snaps, quantization)
                revision_snaps = assign_stable_ids(revision_snaps, quantization)
                master_snaps = sort_snapshots(master_snaps)
                revision_snaps = sort_snapshots(revision_snaps)

            # Alignment: transform revision to master coordinate system
            alignment_result = None
            if config.alignment.enabled:
                span.set_attribute("cad.compare.alignment", True)
                logger.info("Running alignment ladder")
                alignment_result = align_drawings(
                    master_snaps, revision_snaps, config.alignment, revision_point_scale=unit_scale
                )
                span.set_attribute("cad.align.method", alignment_result.method.value)
                span.set_attribute("cad.align.confidence", alignment_result.confidence)

                if alignment_result.confidence > 0:
                    revision_snaps = apply_alignment(revision_snaps, alignment_result)
                    logger.info(
                        "Alignment applied: method=%s confidence=%.4f",
                        alignment_result.method.value,
                        alignment_result.confidence,
                    )
                else:
                    logger.warning(
                        "Alignment failed: %s",
                        alignment_result.guidance or "no guidance",
                    )

            logger.info(
                "Matching entities: %d master, %d revision",
                len(master_snaps),
                len(revision_snaps),
            )
            identify_block_families(master_doc, master_snaps)
            identify_block_families(revision_doc, revision_snaps)
            match_result = match_entities(master_snaps, revision_snaps, config)

            # Log match statistics with confidence
            confidences = [p.confidence for p in match_result.pairs]
            ambiguous_count = sum(1 for p in match_result.pairs if p.ambiguous)
            avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
            logger.info(
                "Matched %d pairs (avg confidence=%.3f, %d ambiguous), "
                "%d master-only, %d revision-only",
                len(match_result.pairs),
                avg_conf,
                ambiguous_count,
                len(match_result.master_only),
                len(match_result.revision_only),
            )
            classified = classify_changes(match_result, config)
            prepare_block_changes(
                classified, master_doc, revision_doc, unit_scale, profile_warnings
            )

            # Build match summary
            method_dist: dict[str, int] = {}
            for p in match_result.pairs:
                key = p.method.value
                method_dist[key] = method_dist.get(key, 0) + 1

            match_summary = MatchSummary(
                total_pairs=len(match_result.pairs),
                avg_confidence=avg_conf,
                ambiguous_count=ambiguous_count,
                method_distribution=method_dist,
            )

            # Build final result: sort if canonical, attach alignment
            final_changes = classified.changes
            if config.use_canonical:
                final_changes = sort_changes(final_changes)

            result = ComparisonResult(
                source_sha256=source_sha256,
                changes=final_changes,
                summary=classified.summary,
                config=classified.config,
                alignment_result=alignment_result,
                match_summary=match_summary,
                warnings=profile_warnings,
            )

            logger.info("Classification: %s", result.summary)

            span.set_attribute("cad.compare.total_changes", result.total_changes)

            source_hashes(master_path, revision_path, source_sha256)
            return result

    def generate_outputs(
        self,
        master_path: str | Path,
        revision_path: str | Path,
        result: ComparisonResult,
        output_dir: str | Path,
    ) -> ComparisonOutputs:
        """Generate all output artifacts from a comparison result.

        Args:
            master_path: Path to the master DXF (base for overlay).
            revision_path: Path to the revision DXF.
            result: Classified comparison result.
            output_dir: Directory for output files.

        Returns:
            ComparisonOutputs with paths to generated files.
        """
        with tracer.start_as_current_span("cad.compare.engine.generate_outputs") as span:
            output_dir = Path(output_dir)
            changelog = generate_changelog(result)
            with staged_artifacts(output_dir, Path(master_path), Path(revision_path)) as staging:
                (staging / "changelog.json").write_text(changelog.to_json(), encoding="utf-8")
                (staging / "changelog.txt").write_text(changelog.to_text(), encoding="utf-8")

                diff_overlay_path = None
                try:
                    write_diff_overlay(
                        master_path,
                        result,
                        staging / "diff_overlay.dxf",
                        revision_path=revision_path,
                    )
                    diff_overlay_path = output_dir / "diff_overlay.dxf"
                except ComparisonSourceChangedError:
                    raise
                except Exception as e:
                    span.record_exception(e)
                    logger.error("Failed to generate diff overlay", exc_info=True)

                if result.source_sha256 is not None:
                    source_hashes(master_path, revision_path, result.source_sha256)

            span.set_attribute("cad.compare.overlay_generated", diff_overlay_path is not None)
            span.set_attribute("cad.compare.changelog_entries", len(changelog.entries))

            return ComparisonOutputs(
                result=result,
                changelog=changelog,
                diff_overlay_path=diff_overlay_path,
                master_path=Path(master_path),
                revision_path=Path(revision_path),
            )

    @staticmethod
    def build_compare_response(
        result: ComparisonResult,
        outputs: ComparisonOutputs,
    ) -> dict:
        """Build a typed data dict suitable for PlatformResponse.data.

        Keys: summary, total_changes, match_summary, diff_summary,
              changelog_entry_count, render_available.
        """
        diff_summary = generate_summary(result)
        data: dict = {
            "summary": result.summary,
            "total_changes": result.total_changes,
            "match_summary": (result.match_summary.model_dump() if result.match_summary else None),
            "diff_summary": diff_summary.model_dump(),
            "changelog_entry_count": len(outputs.changelog.entries),
            "render_available": outputs.diff_overlay_path is not None,
        }
        if result.warnings:
            data["warnings"] = result.warnings
        return data
