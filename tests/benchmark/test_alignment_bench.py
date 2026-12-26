"""Measure identity alignment on a reordered 5,000-entity structural grid."""

import pytest

from cad_dxf_agent.core.comparison.alignment import align_drawings
from cad_dxf_agent.models.cad_schema import EntityType, Point2D
from cad_dxf_agent.models.comparison_schema import (
    AlignmentConfig,
    AlignmentMethod,
    GeometrySnapshot,
)

pytestmark = pytest.mark.benchmark


def test_align_reordered_grid(benchmark):
    original = [
        GeometrySnapshot(
            handle=f"{i + 1:X}",
            layer="STRUCTURAL",
            entity_type=EntityType.LINE,
            points=[Point2D(x=i % 100, y=i // 100), Point2D(x=i % 100 + 0.5, y=i // 100)],
        )
        for i in range(5000)
    ]
    revision = list(reversed(original))
    result = benchmark(align_drawings, original, revision, AlignmentConfig(enabled=True))
    assert result.method == AlignmentMethod.identity
    assert result.diagnostics.overlap_ratio == 1
