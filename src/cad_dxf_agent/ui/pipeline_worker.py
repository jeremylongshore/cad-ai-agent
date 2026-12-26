"""Pipeline worker — runs plan/apply stages on a background QThread."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QThread, Signal

from ..core.edit_engine import EditEngine
from ..core.plan_converter import changeset_to_plan, drawing_digest
from ..core.preview_builder import EditPreviewBuilder
from ..core.preview_model import PreviewModel
from ..core.revision_notes import insert_revision_note
from ..core.save_as import staged_save
from ..core.semantic_model import build_planner_context
from ..core.validators import validate_changeset
from ..llm.planner import run_planner
from ..models.cad_schema import DrawingContext
from ..models.changes_schema import ValidationResult
from ..models.config_schema import RevisionNoteConfig, RuleConfig
from ..models.dimensions import DimensionReceipt
from ..models.ops_schema import AppliedChange, ChangeSet
from ..models.preview_schema import EditPreview
from ..settings import settings

logger = logging.getLogger(__name__)


class PipelineStage(StrEnum):
    """Named stages in the plan/apply pipeline."""

    BUILD_CONTEXT = "Build Context"
    RENDER_VISION = "Render Vision"
    RUN_PLANNER = "Run Planner"
    VALIDATE = "Validate"
    PREVIEW = "Preview"
    EDIT_ENGINE = "Edit Engine"
    SAVE = "Save"
    REVISION_NOTES = "Revision Notes"


@dataclass
class StageResult:
    """Timing and outcome for a single pipeline stage."""

    stage: PipelineStage
    duration_ms: float
    success: bool = True
    error: str = ""


@dataclass
class PlanResult:
    """Outcome of a plan run."""

    changeset: ChangeSet
    validation: ValidationResult
    preview: PreviewModel
    stages: list[StageResult] = field(default_factory=list)
    source_sha256: str = ""


@dataclass
class SelectionReview:
    selection: ChangeSet
    source_sha256: str
    preview: EditPreview


@dataclass
class ApplyResult:
    """Outcome of an apply run."""

    applied_changes: list[AppliedChange]
    output_path: str
    note_text: str
    engine_doc: Any
    stages: list[StageResult] = field(default_factory=list)
    receipt: DimensionReceipt | None = None


class PipelineWorker(QThread):
    """Runs pipeline stages off the main thread.

    Usage::

        worker = PipelineWorker()
        worker.setup_plan(prompt, context, rule_config)
        worker.plan_succeeded.connect(on_ok)
        worker.plan_failed.connect(on_err)
        worker.start()
    """

    # Signals
    stage_started = Signal(str)
    stage_finished = Signal(str, float)  # stage name, duration_ms
    plan_succeeded = Signal(object)
    reviewed = Signal(object)  # PlanResult
    plan_failed = Signal(str)  # error message
    apply_succeeded = Signal(object)  # ApplyResult
    apply_failed = Signal(str)  # error message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode: str = ""  # "plan" or "apply"
        self._cancelled = False
        self._digest = ""
        self._review: SelectionReview | None = None

        # Plan params
        self._prompt: str = ""
        self._context: DrawingContext | None = None
        self._rule_config: RuleConfig | None = None

        # Apply params
        self._changeset: ChangeSet | None = None
        self._dxf_path: Path | None = None
        self._output_path: str = ""
        self._source_path: Path | None = None
        self._rev_config: RevisionNoteConfig | None = None

    # ── Setup ──────────────────────────────────────────────────

    def setup_plan(
        self,
        prompt: str,
        context: DrawingContext,
        rule_config: RuleConfig,
        dxf_path: Path | None = None,
    ) -> None:
        """Configure for a plan run. Call before start()."""
        self._mode = "plan"
        self._prompt = prompt
        self._context = context
        self._rule_config = rule_config
        self._dxf_path = dxf_path

    def setup_review(
        self,
        selection: ChangeSet,
        context: DrawingContext,
        rules: RuleConfig,
        path: Path,
        digest: str,
    ) -> None:
        self._mode = "review"
        self._changeset = selection.model_copy(deep=True)
        self._context = context
        self._rule_config = rules
        self._dxf_path = path
        self._digest = digest

    def _review_selection(self):
        assert self._context and self._changeset and self._rule_config and self._dxf_path
        validation = validate_changeset(self._changeset, self._context, self._rule_config)
        plan = changeset_to_plan(
            self._changeset, validation, request_id="", source_sha256=self._digest
        )
        preview = EditPreviewBuilder(self._context, self._rule_config).build(
            plan, source_path=self._dxf_path
        )
        self.reviewed.emit(SelectionReview(self._changeset, self._digest, preview))

    def setup_apply(
        self,
        changeset: ChangeSet,
        dxf_path: Path,
        output_path: str,
        rule_config: RuleConfig,
        rev_config: RevisionNoteConfig,
        *,
        source_path: Path | None = None,
        source_sha256: str = "",
        review: SelectionReview | None = None,
    ) -> None:
        """Configure for an apply run. Call before start()."""
        self._mode = "apply"
        self._source_path = source_path
        self._digest = source_sha256
        self._review = review
        self._changeset = changeset
        self._dxf_path = dxf_path
        self._output_path = output_path
        self._rule_config = rule_config
        self._rev_config = rev_config

    def cancel(self) -> None:
        """Request cancellation (checked between stages)."""
        self._cancelled = True

    # ── Thread entry ───────────────────────────────────────────

    def run(self) -> None:  # noqa: A003
        """QThread entry point — dispatches to plan or apply."""
        self._cancelled = False
        try:
            if self._mode == "plan":
                self._run_plan()
            elif self._mode == "review":
                self._review_selection()
            elif self._mode == "apply":
                self._run_apply()
            else:
                self.plan_failed.emit(f"Unknown mode: {self._mode}")
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            logger.error("Pipeline worker error: %s", msg)
            if self._mode == "plan":
                self.plan_failed.emit(msg)
            else:
                self.apply_failed.emit(msg)

    # ── Plan pipeline ──────────────────────────────────────────

    def _run_plan(self) -> None:
        assert self._context is not None
        assert self._rule_config is not None
        stages: list[StageResult] = []

        digest = drawing_digest(self._dxf_path) if self._dxf_path else ""
        # Stage 1: Build context
        drawing_ctx, sr = self._timed_stage(
            PipelineStage.BUILD_CONTEXT,
            lambda: build_planner_context(self._context),  # type: ignore[arg-type]
        )
        stages.append(sr)
        if not sr.success or self._cancelled:
            self.plan_failed.emit(sr.error or "Cancelled")
            return

        # Stage 1.5: Render for vision (optional)
        image_path = None
        if (
            self._dxf_path
            and settings.vision_enabled
            and settings.llm_provider.lower() not in ("mock", "mock-agent", "chat-completions")
        ):
            try:
                from ..core.renderer import render_dxf_to_png

                render_result, sr = self._timed_stage(
                    PipelineStage.RENDER_VISION,
                    lambda: render_dxf_to_png(self._dxf_path, dpi=settings.render_dpi),  # type: ignore[arg-type]
                )
                stages.append(sr)
                if sr.success and render_result is not None and render_result.success:
                    image_path = render_result.output_path
                    logger.info("Vision render: %s", image_path)
                elif not sr.success:
                    logger.warning("Vision render failed: %s (continuing without)", sr.error)
            except ImportError:
                logger.info("matplotlib not installed, skipping vision render")

        # Stage 2: Run planner
        changeset, sr = self._timed_stage(
            PipelineStage.RUN_PLANNER,
            lambda: run_planner(
                self._prompt,
                drawing_ctx,
                image_path=image_path,
                context=self._context,
                rule_config=self._rule_config,
            ),
        )
        stages.append(sr)
        if not sr.success or self._cancelled:
            self.plan_failed.emit(sr.error or "Cancelled")
            return

        # Stage 3: Validate
        validation, sr = self._timed_stage(
            PipelineStage.VALIDATE,
            lambda: validate_changeset(changeset, self._context, self._rule_config),  # type: ignore[arg-type]
        )
        stages.append(sr)
        if not sr.success or self._cancelled:
            self.plan_failed.emit(sr.error or "Cancelled")
            return

        # Stage 4: Preview
        preview, sr = self._timed_stage(
            PipelineStage.PREVIEW,
            lambda: PreviewModel(changeset, self._context, validation),  # type: ignore[arg-type]
        )
        stages.append(sr)
        if not sr.success or self._cancelled:
            self.plan_failed.emit(sr.error or "Cancelled")
            return

        result = PlanResult(
            changeset=changeset,
            validation=validation,
            preview=preview,
            source_sha256=digest,
            stages=stages,
        )
        self.plan_succeeded.emit(result)

    # ── Apply pipeline ─────────────────────────────────────────

    def _run_apply(self) -> None:
        assert self._changeset is not None
        assert self._dxf_path is not None
        assert self._rule_config is not None
        assert self._rev_config is not None
        stages: list[StageResult] = []

        digest = drawing_digest(self._dxf_path)
        if self._digest and digest != self._digest:
            raise ValueError("The drawing changed. Plan the edit again.")
        if self._review and (
            self._review.source_sha256 != digest
            or self._review.selection != self._changeset
            or self._review.preview.status != "ready"
        ):
            raise ValueError("Review the current drawing and selected operations again.")
        # Stage 1: Edit engine
        engine, sr = self._timed_stage(
            PipelineStage.EDIT_ENGINE,
            lambda: self._do_apply_engine(),
        )
        stages.append(sr)
        if not sr.success or self._cancelled:
            self.apply_failed.emit(sr.error or "Cancelled")
            return

        engine_obj, results = engine

        failed = [change.description for change in results if not change.success]
        if failed:
            self.apply_failed.emit("Selected operations failed: " + "; ".join(failed))
            return

        if self._review and self._review.preview.dimension_updates != engine_obj.dimension_updates:
            raise ValueError("The regenerated dimensions differ from the reviewed selection.")

        receipt = None
        with staged_save(
            Path(self._output_path), ".dxf", self._dxf_path, self._source_path
        ) as staged:
            _, sr = self._timed_stage(PipelineStage.SAVE, lambda: engine_obj.save(staged))
            stages.append(sr)
            if not sr.success or self._cancelled:
                raise RuntimeError(sr.error or "Cancelled")

            note_text = ""
            if self._rev_config.enabled:
                # A failed optional annotation must leave the complete base edit intact.
                annotated = staged.with_name("annotated.dxf")
                note_text, sr = self._timed_stage(
                    PipelineStage.REVISION_NOTES,
                    lambda: insert_revision_note(staged, annotated, results, self._rev_config),
                )
                stages.append(sr)
                if sr.success:
                    annotated.replace(staged)
                else:
                    note_text = ""
                    logger.warning("Revision note failed: %s", sr.error)
            engine_obj.verify_delivery(staged)
            if digest != drawing_digest(self._dxf_path):
                raise ValueError("The drawing changed during apply. Plan the edit again.")
            if engine_obj.dimension_updates:
                receipt = DimensionReceipt(
                    source_sha256=digest,
                    output_sha256=drawing_digest(staged),
                    drivers=sorted(engine_obj.dimension_drivers),
                    dimension_updates=engine_obj.dimension_updates,
                )
            if self._cancelled:
                raise RuntimeError("Cancelled")

        result = ApplyResult(
            applied_changes=results,
            receipt=receipt,
            output_path=self._output_path,
            note_text=note_text,
            engine_doc=engine_obj.doc,
            stages=stages,
        )
        self.apply_succeeded.emit(result)

    def _do_apply_engine(self):
        """Create EditEngine and apply changeset. Returns (engine, results)."""
        engine = EditEngine(self._dxf_path, self._rule_config)  # type: ignore[arg-type]
        results = engine.apply_changeset(self._changeset)  # type: ignore[arg-type]
        return engine, results

    # ── Timing helper ──────────────────────────────────────────

    def _timed_stage(self, stage: PipelineStage, func):
        """Run *func*, emit stage signals, and return (result, StageResult)."""
        self.stage_started.emit(stage.value)
        t0 = time.monotonic()
        try:
            result = func()
            duration_ms = (time.monotonic() - t0) * 1000
            sr = StageResult(stage=stage, duration_ms=duration_ms)
            self.stage_finished.emit(stage.value, duration_ms)
            return result, sr
        except Exception as exc:
            duration_ms = (time.monotonic() - t0) * 1000
            sr = StageResult(
                stage=stage,
                duration_ms=duration_ms,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
            )
            self.stage_finished.emit(stage.value, duration_ms)
            return None, sr
