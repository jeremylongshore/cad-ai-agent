"""Read AcDbDimAssoc objects, separately from owner and persistent reactor tags."""

from collections import defaultdict

from ezdxf.entities import Dimension, Line
from ezdxf.entities.dxfentity import DXFTagStorage
from ezdxf.lldxf.tags import Tags
from ezdxf.math import Vec3

from ..models.dimensions import Association, Endpoint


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
    return records, owners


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
    if dim.dimtype not in {0, 1} or dim.dxftype() != "DIMENSION":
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
    if flags != [3]:
        issues.append("Expected two associated extension points")
    if any(values(70)) or any(values(71)):
        issues.append("Cross-space or rotated association mode")
    if any(values(301) + values(302)) or values(332) or any(values(75)):
        issues.append("External, intersecting or chained reference")
    starts = [i for i, (code, _) in enumerate(tags) if code == 1]
    if values(1) != ["AcDbOsnapPointRef"] * 2 or len(sources) != 2 or len(values(72)) != 2:
        issues.append("Incomplete or multiple point references")
    else:
        for index, start in enumerate(starts):
            group = tags[start : starts[1] if index == 0 else None]
            handles = [v for c, v in group if c == 331]
            snaps = [v for c, v in group if c == 72]
            if len(handles) != 1 or snaps not in ([1], [13]):
                issues.append("Unsupported snap or nested source")
                continue
            point = dim.dxf.get(f"defpoint{index + 2}")
            if point is None:
                issues.append("Missing definition point")
                continue
            snaps_at = [Vec3(v) for c, v in group if c == 10]
            if len(snaps_at) != 1 or snaps_at[0].distance(point) > 1e-8:
                issues.append("Stored snap disagrees with definition point")
                continue
            matches = endpoint_matches(doc, dim, point, handles[0])
            if len(matches) != 1 or (snaps == [13] and matches[0].endpoint != "start"):
                issues.append("Expected one matching LINE endpoint on this layout")
                continue
            if handle not in doc.entitydb[handles[0]].get_reactors():
                issues.append("Source is missing its association reactor")
            endpoints.append(matches[0])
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
