import math

import pytest
from ezdxf.math import ConstructionArc, ConstructionCircle, ConstructionLine, Vec2

from cad_dxf_agent.core.projected_curve import ProjectedArc
from cad_dxf_agent.core.redline_targets import _Footprint


@pytest.mark.parametrize(
    ("stroke", "crosses"),
    [
        (ConstructionLine(Vec2(-1, 1), Vec2(5, 1)), True),
        (ConstructionLine(Vec2(-1, -2), Vec2(1, -0.1)), False),
        (ConstructionLine(Vec2(4, 2), Vec2(4, 2)), True),
        (ConstructionCircle(Vec2(2, 1), 0.25), True),
        (ConstructionCircle(Vec2(2, 1), 5), False),
        (ConstructionCircle(Vec2(2, 3), 1), True),
        (ConstructionCircle(Vec2(2, 3.001), 1), False),
        (ConstructionArc(Vec2(2, 3), 1, 200, 320), True),
        (ConstructionArc(Vec2(2, 3), 1, 20, 160), False),
        (ProjectedArc(Vec2(2, 3), Vec2(3, 0), Vec2(0, 1), 0, math.tau), True),
        (ProjectedArc(Vec2(2, 3.1), Vec2(3, 0), Vec2(0, 1), 0, math.tau), False),
        (ProjectedArc(Vec2(2, 1), Vec2(5, 0), Vec2(0, 0), 0, math.pi), True),
        (ProjectedArc(Vec2(-2, 1), Vec2(1, 0), Vec2(0, 0), 0, math.tau), False),
    ],
)
def test_stroke_must_reach_the_marked_rectangle(stroke, crosses):
    window = _Footprint(((0, 0), (4, 0), (4, 2), (0, 2)))
    assert window.crosses(stroke) is crosses
