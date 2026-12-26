"""Read AcDbDimAssoc objects, separately from owner and persistent reactor tags."""

from collections import defaultdict
from math import isclose

from ezdxf.entities import Circle, Dimension, Line
from ezdxf.entities.dxfentity import DXFTagStorage
from ezdxf.lldxf.const import DIM_ORDINATE
from ezdxf.lldxf.tags import Tags
from ezdxf.math import Vec3

from ..models.dimensions import Association, Endpoint
from .dimension_forms import (
    ANGULAR,
    CIRCULAR,
    EPS,
    LINE_POINTS,
    native_measurement,
    ordinate_fields,
    spoke,
)


def index_links(doc):
    records = {}
    owners = defaultdict(list)
    for obj in doc.objects:
        if obj.dxftype() != "DIMASSOC":
            continue
        tags = Tags()
        if isinstance(obj, DXFTagStorage) and obj.xtags.has_subclass("AcDbDimAssoc"):
            tags = obj.xtags.get_subclass("AcDbDimAssoc")
        records[obj.dxf.handle] = tags
        for target in {value for code, value in tags if code == 330}:
            owners[target].append(obj.dxf.handle)
    # A corrupt single-point reference can name a different object while
    # the original source still points back to this record. Retain both
    # handles for review, never use the backlink to repair a forward pick.
    reactors = defaultdict(set)
    if records:
        for layout in doc.layouts:
            for entity in layout:
                if not isinstance(entity, Dimension) and entity.reactors:
                    for key in entity.get_reactors():
                        if key in records:
                            reactors[key].add(entity.dxf.handle)
    return records, owners, reactors


def attached_handle(dim: Dimension) -> str | None:
    if not dim.has_extension_dict:
        return None
    item = dim.get_extension_dict().get("ACAD_DIMASSOC")
    if item is None or isinstance(item, str):
        return item
    return str(item.dxf.handle)


def endpoint_matches(doc, dim, point, handle):
    """Require the named LINE on this layout. Never search for nearby geometry."""
    line = doc.entitydb.get(handle)
    if not isinstance(line, Line) or not line.is_alive or line.dxf.owner != dim.dxf.owner:
        return []
    return [
        Endpoint(handle=handle, endpoint=side)
        for side in ("start", "end")
        if Vec3(line.dxf.get(side)).distance(point) <= 1e-8
    ]


def _circle_pick(doc, dim, source, point):
    circle = doc.entitydb.get(source)
    if (
        not isinstance(circle, Circle)
        or circle.dxftype() != "CIRCLE"
        or circle.dxf.owner != dim.dxf.owner
        or circle.dxf.extrusion != Vec3(0, 0, 1)
    ):
        raise ValueError("Expected one planar CIRCLE on this layout")
    if not isclose(circle.dxf.center.distance(point), 0, abs_tol=EPS):
        raise ValueError("Circle center or radius disagrees with dimension")
    if dim.dimtype in CIRCULAR:
        center, arm = spoke(dim)
        if center.distance(circle.dxf.center) > EPS or abs(arm.magnitude - circle.dxf.radius) > EPS:
            raise ValueError("Circle center or radius disagrees with dimension")
    return Endpoint(handle=source, endpoint="center")


def inspect_link(doc, dim, handle, attached, tags) -> Association:
    """DXF DIMASSOC, groups 90 (point mask), 1 (start reference), 72 and 331."""

    def values(code):
        return [v for c, v in tags if c == code]

    flags = values(90)
    issues: list[str] = []
    endpoints: list[Endpoint] = []
    sources = [v for c, v in tags if c in {331, 332} and v != "0"]
    if attached != handle or values(330) != [dim.dxf.handle]:
        issues.append("Broken association ownership")
    elif doc.entitydb[handle].dxf.owner != dim.get_extension_dict().dictionary.dxf.handle:
        issues.append("Wrong extension dictionary")
    if any(doc.entitydb.get(source) is None for source in sources):
        issues.append("Missing source geometry")
    ordinate = dim.dimtype == DIM_ORDINATE
    if (
        dim.dimtype not in LINE_POINTS
        and dim.dimtype not in CIRCULAR
        and not ordinate
        or dim.dxftype() != "DIMENSION"
    ):
        return Association(
            handle=handle,
            flags=flags[0] if len(flags) == 1 else None,
            snaps=values(72),
            sources=sources,
            issues=issues,
            endpoints=[],
        )
    if handle not in dim.get_reactors():
        issues.append("Dimension is missing its association reactor")
    circular = dim.dimtype in CIRCULAR
    mask = flags[0] if len(flags) == 1 else None
    fields = ordinate_fields(mask) if ordinate else LINE_POINTS.get(dim.dimtype, ())
    size = 1 if circular else len(fields)
    expected_flags = 2 if circular else (1 << size) - 1
    valid_mask = bool(fields) if ordinate else flags == [expected_flags]
    if not valid_mask:
        issues.append("Unexpected association point mask")
    if any(values(70)) or any(values(71)):
        issues.append("Cross-space or rotated association mode")
    if any(values(301) + values(302)) or values(332) or any(values(75)):
        issues.append("External, intersecting or chained reference")
    starts = [i for i, (code, _) in enumerate(tags) if code == 1]
    if (
        values(1) != ["AcDbOsnapPointRef"] * size
        or len(sources) != size
        or len(values(72)) != size
        or len(values(10)) != size
    ):
        issues.append("Incomplete or multiple point references")
    else:
        for index, start in enumerate(starts):
            group = tags[start : starts[index + 1] if index + 1 < size else None]
            handles = [v for c, v in group if c == 331]
            snaps = [v for c, v in group if c == 72]
            if len(handles) != 1 or any(v for c, v in group if c == 91):
                issues.append("Unsupported nested source")
                continue
            snaps_at = [Vec3(v) for c, v in group if c == 10]
            if len(snaps_at) != 1:
                issues.append("Missing or repeated snap location")
                continue
            point = dim.dxf.get(fields[index]) if not circular else snaps_at[0]
            if point is None or not isclose(snaps_at[0].distance(point), 0, abs_tol=EPS):
                issues.append("Stored snap disagrees with definition point")
                continue
            if circular or (ordinate and snaps == [3]):
                if snaps != [3]:
                    issues.append("Expected circle center snap")
                    continue
                try:
                    pick = _circle_pick(doc, dim, handles[0], point)
                except ValueError as exc:
                    issues.append(str(exc))
                    continue
            else:
                matches = endpoint_matches(doc, dim, point, handles[0])
                if (
                    len(matches) != 1
                    or snaps not in ([1], [13])
                    or (snaps == [13] and matches[0].endpoint != "start")
                ):
                    issues.append("Expected one matching LINE endpoint on this layout")
                    continue
                pick = matches[0]
            if handle not in doc.entitydb[pick.handle].get_reactors():
                issues.append("Source is missing its association reactor")
            endpoints.append(pick)
    if not issues and dim.dimtype in ANGULAR:
        if dim.dimtype == 2 and (
            sources[0] != sources[1] or sources[2] != sources[3] or sources[0] == sources[2]
        ):
            issues.append("Expected two distinct LINE pairs")
        if dim.dimtype == 5 and len({(e.handle, e.endpoint) for e in endpoints}) != 3:
            issues.append("Expected three distinct angular picks")
    if not issues and (ordinate or dim.dimtype in ANGULAR | CIRCULAR):
        try:
            measured = native_measurement(dim)
            if not isclose(
                dim.dxf.get("actual_measurement", measured), measured, abs_tol=EPS, rel_tol=0
            ):
                issues.append("Stored measurement disagrees with geometry")
        except ValueError as exc:
            issues.append(str(exc))
    if len(endpoints) == 2 and endpoints[0] == endpoints[1]:
        issues.append("Coincident extension points")
    return Association(
        handle=handle,
        flags=flags[0] if len(flags) == 1 else None,
        snaps=values(72),
        sources=sources,
        issues=list(dict.fromkeys(issues)),
        endpoints=endpoints,
    )
