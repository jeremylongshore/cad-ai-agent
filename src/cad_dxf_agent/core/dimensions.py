"""Trace dimension dependencies before native geometry is changed."""

from ezdxf.document import Drawing
from ezdxf.entities import Dimension
from ezdxf.lldxf.const import DIM_ORDINATE, DIM_ORDINATE_TYPE, DXFError
from ezdxf.math import Vec3
from ezdxf.units import unit_name

from ..models.dimensions import DimensionReport, DimensionRow, Impact, Relation, ReviewerMapping
from .dimension_forms import ANGULAR, CIRCULAR, LINE_POINTS
from .dimension_graphics import MAX_CHECKS, check_graphics
from .dimension_links import attached_handle, endpoint_matches, index_links, inspect_link

_KINDS = {
    0: "linear",
    1: "aligned",
    2: "angular",
    3: "diameter",
    4: "radial",
    5: "angular (3 points)",
    6: "ordinate",
    8: "arc length",
    9: "large radial",
}


def _style(dim, review):
    angular = dim.dimtype in {2, 5}
    try:
        style = dim.override()
        precision = style.get("dimdec", 2)
        if angular and style.get("dimadec", -1) != -1:
            precision = style.get("dimadec")
        return precision, style.get("dimaunit" if angular else "dimlunit"), style.get("dimlfac", 1)
    except (DXFError, KeyError, ValueError, TypeError, IndexError):
        review.append("Missing or unreadable dimension style")
        return None, None, None


def definition_points(dim):
    return {
        key: tuple(dim.dxf.get(key))
        for key in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "defpoint5")
        if dim.dxf.hasattr(key)
    }


def _row(doc, layout, dim, records, owners, reactors, changes, deleted, choice) -> DimensionRow:
    handle = dim.dxf.handle
    attached = attached_handle(dim)
    keys = list(owners.get(handle, []))
    if attached and attached not in keys:
        keys.append(attached)
    links = [inspect_link(doc, dim, key, attached, records.get(key, [])) for key in keys]
    for link in links:
        unexpected = reactors.get(link.handle, set()).difference(link.sources)
        if unexpected:
            link.sources.extend(sorted(unexpected))
            link.issues.append("Source reactor disagrees with association")
    review = [issue for link in links for issue in link.issues]
    sources = {source for link in links for source in link.sources}
    points = definition_points(dim)
    kind = _KINDS.get(dim.dimtype, dim.dxftype())
    if dim.dimtype == DIM_ORDINATE and links:
        kind = "ordinate X" if dim.dxf.dimtype & DIM_ORDINATE_TYPE else "ordinate Y"
    supported = dim.dxftype() == "DIMENSION" and (
        dim.dimtype in LINE_POINTS or dim.dimtype in CIRCULAR or dim.dimtype == DIM_ORDINATE
    )
    if dim.dimtype == DIM_ORDINATE and (dim.dxf.dimtype & 128 or dim.dxf.get("text_rotation", 0)):
        supported = False
    if dim.dimtype in ANGULAR | CIRCULAR:
        expected = {"LINE"} if dim.dimtype in ANGULAR else {"CIRCLE", "ARC"}
        if dim.dxf.dimtype & 128 or any(
            (source := doc.entitydb.get(h)) is not None and source.dxftype() not in expected
            for h in sources
        ):
            supported = False
    if not supported:
        review.insert(0, f"Unsupported {kind} dimension")
    relation: Relation
    impact: Impact
    if not links:
        relation = "detached"
        review.append("No native association")
    elif len(links) > 1:
        relation = "ambiguous"
        review.append("Multiple association records")
    elif not supported:
        relation = "unsupported"
    elif review:
        relation = "broken"
    else:
        relation = "linked"

    if choice:
        if (
            not supported
            or dim.dimtype not in {0, 1}
            or relation == "linked"
            or choice.layout != layout
        ):
            raise ValueError(f"Invalid mapping for dimension {handle}.")
        for i, pick in enumerate(choice.points, 2):
            point = dim.dxf.get(f"defpoint{i}")
            if point is None or endpoint_matches(doc, dim, point, pick.handle) != [pick]:
                raise ValueError(f"Check the selected LINE endpoint for {handle} point {i}.")
        if choice.points[0] == choice.points[1]:
            raise ValueError("Select two distinct endpoints.")
        relation = "mapped"
        # Keep even a disputed native dependency visible when a reviewer
        # proposes a different source. Only choice.points defines the mapping.
        sources.update(pick.handle for pick in choice.points)
        review.append("Reviewer mapping only, native association unchanged")
    changed = sources & changes
    if sources & deleted:
        impact = "deleted"
        review.append("Source will be deleted")
    elif changed:
        impact = "affected"
        review.append("Source will change. Dimension graphics may be stale")
    elif relation not in ("linked", "mapped"):
        impact = "unknown"
    else:
        impact = "unrelated" if changes else "linked"

    if dim.dxf.text not in ("", "<>"):
        review.append("Manual dimension text")
    if dim.dxf.extrusion != Vec3(0, 0, 1):
        review.append("Non-planar dimension orientation")
    if dim.dxf.layer not in doc.layers or doc.layers.get(dim.dxf.layer).is_locked():
        review.append("Missing or locked dimension layer")
    graphics = dim.dxf.get("geometry")
    if not graphics or graphics not in doc.blocks:
        review.append("Missing dimension graphics")
    precision, unit_format, scale = _style(dim, review)
    return DimensionRow(
        layout=layout,
        handle=handle,
        layer=dim.dxf.layer,
        kind=kind,
        style=dim.dxf.dimstyle,
        precision=precision,
        unit_format=unit_format,
        scale=scale,
        text=dim.dxf.text,
        graphics=graphics,
        definition_points=points,
        associations=links,
        reviewer=choice,
        sources=sorted(sources),
        changed_sources=sorted(changed),
        relation=relation,
        impact=impact,
        review=list(dict.fromkeys(review)),
    )


def inspect_dimensions(
    doc: Drawing, digest: str, *, edited=(), deleted=(), mapping: ReviewerMapping | None = None
) -> DimensionReport:
    """Describe proposed mutations in the source frame, before any deletion or transform."""
    edits = {s.upper() for s in edited}
    removals = {s.upper() for s in deleted}
    changes = edits | removals
    if mapping and mapping.source_sha256 != digest:
        raise ValueError("Reviewer mapping belongs to a different drawing.")
    choices = {c.dimension: c for c in mapping.choices} if mapping else {}
    if mapping and len(choices) != len(mapping.choices):
        raise ValueError("Choose only one mapping per dimension.")
    records, owners, reactors = index_links(doc)
    rows = [
        _row(
            doc,
            layout.name,
            dim,
            records,
            owners,
            reactors,
            changes,
            removals,
            choices.pop(dim.dxf.handle, None),
        )
        for layout in doc.layouts
        for dim in layout
        if isinstance(dim, Dimension)
    ]
    if choices:
        raise ValueError("Unknown dimension in reviewer mapping.")
    checked = 0
    for row in rows:
        if not row.changed_sources or row.relation not in ("linked", "mapped"):
            continue
        if checked >= MAX_CHECKS:
            row.review.append("Dimension rendering limit reached. Check graphics manually")
            continue
        checked += 1
        dim = doc.entitydb[row.handle]
        assert isinstance(dim, Dimension)
        reason = check_graphics(dim)
        if reason and reason not in row.review:
            row.review.append(reason)
    used = {link.handle for row in rows for link in row.associations}
    return DimensionReport(
        source_sha256=digest,
        units=unit_name(doc.units),
        edited=sorted(edits - removals),
        deleted=sorted(removals),
        dimensions=rows,
        unassigned_associations=sorted(records.keys() - used),
    )
