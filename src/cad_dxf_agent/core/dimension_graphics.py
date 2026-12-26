"""Check a proposed renderer against issued dimension graphics without touching them."""

from math import isclose

import ezdxf
from ezdxf.entities import Dimension
from ezdxf.entities.dimstyleoverride import DimStyleOverride
from ezdxf.lldxf.const import DIM_ORDINATE, DXFError
from ezdxf.math import Vec3

# Bound native rendering work independently of the inventory of all dimensions.
MAX_CHECKS = 256
MAX_PRIMITIVES = 128
_NAMES = {
    "LINE": "lines",
    "ARC": "arcs",
    "INSERT": "arrows",
    "MTEXT": "labels",
    "TEXT": "labels",
    "POINT": "definition points",
}


def _equal(left, right):
    if isinstance(left, Vec3) and isinstance(right, Vec3):
        return left.distance(right) <= 1e-8
    if isinstance(left, float) or isinstance(right, float):
        return isclose(left, right, rel_tol=0, abs_tol=1e-8)
    return left == right


def _same_entity(old, rendered):
    # Empty optional attributes can disappear on save. Read their DXF defaults.
    fields = (old.dxfattribs().keys() | rendered.dxfattribs().keys()) - {"handle", "owner"}
    if old.dxftype() == "MTEXT" and old.text != rendered.text:
        return False
    return all(_equal(getattr(old.dxf, key), getattr(rendered.dxf, key)) for key in fields)


def _compare(issued, generated) -> str | None:
    changed = []
    if any(entity.dxftype() not in _NAMES for entity in (*issued, *generated)):
        return "Unsupported dimension graphics"
    for kind, label in _NAMES.items():
        before = [entity for entity in issued if entity.dxftype() == kind]
        after = [entity for entity in generated if entity.dxftype() == kind]
        if len(before) != len(after) or any(
            not _same_entity(a, b) for a, b in zip(before, after, strict=True)
        ):
            changed.append(label)
    if changed:
        return "Saved style would change " + ", ".join(dict.fromkeys(changed))
    return None


def dimension_renderer(style: DimStyleOverride):
    # A saved DIMRND of zero specifies no increment. ezdxf's xround(value, 0)
    # would remove the fraction before DIMDEC is applied. Only adjust this
    # transient render view, never commit it to the drawing's DSTYLE.
    if style.get("dimrnd") == 0:
        style["dimrnd"] = None
    return style.get_renderer()


def check_graphics(dim: Dimension) -> str | None:
    """Return a reason for manual review if a no-op render cannot reproduce the block."""
    try:
        doc = dim.doc
        if doc is None:
            return "Dimension has no source drawing"
        issued = dim.get_geometry_block()
        if issued is None or not len(issued):
            return "Missing dimension graphics"
        if len(issued) > MAX_PRIMITIVES:
            return "Dimension graphics exceed the review limit"
        if dim.dxf.extrusion != Vec3(0, 0, 1) or dim.dxf.get("insert") is not None:
            return "Dimension graphics need a different coordinate frame"
        # A renderer modifies its dimension and can create arrow blocks in its
        # output layout. Use an unbound entity and a separate output document.
        clone = Dimension.new(
            dxfattribs=dim.dxfattribs(drop={"handle", "owner", "geometry"}), doc=doc
        )
        renderer = dimension_renderer(DimStyleOverride(clone, dim.override().dimstyle_attribs))
        target = ezdxf.new(doc.dxfversion).modelspace()
        renderer.render(target)
        renderer.finalize()
        if dim.dimtype == DIM_ORDINATE and not _equal(
            dim.dxf.get("text_midpoint"), clone.dxf.text_midpoint
        ):
            return "Ordinate text position differs from the leader"
        return _compare(issued, target)
    except (
        DXFError,
        ValueError,
        ArithmeticError,
        TypeError,
        LookupError,
        AttributeError,
        NotImplementedError,
    ):
        return "Could not reproduce issued dimension graphics"
