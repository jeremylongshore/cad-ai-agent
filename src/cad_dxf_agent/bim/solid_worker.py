"""Private one-shot worker. No native BRep or IFC content crosses back to the host."""

from __future__ import annotations

import hashlib
import io
import json
import math
import sys
from importlib.metadata import version

import ifcopenshell
import ifcopenshell.geom as geom
from ifcopenshell import ifcopenshell_wrapper
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Trsf
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Iterator, TopoDS_Shape
from rtree import index

MAX_PAIRS = 2_000
MAX_BREP_BYTES = 64 * 1024**2
KERNEL_EPS = 1e-7


def volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, True)
    return float(props.Mass())


def boolean(operation):
    if not operation.IsDone():
        raise ValueError("Boolean operation failed")
    result = operation.Shape()
    if result.IsNull() or not BRepCheck_Analyzer(result).IsValid():
        raise ValueError("Invalid Boolean result")
    return result


def solid_union(shape):
    """Reject open shells and mixed dimensional bodies. Avoid summing overlapping parts."""
    queue = [shape]
    result = None
    inspected = 0
    while queue:
        part = queue.pop()
        inspected += 1
        if inspected > 128:
            raise ValueError("Too many solid parts")
        if part.ShapeType() in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
            it = TopoDS_Iterator(part)
            while it.More():
                queue.append(it.Value())
                if len(queue) > 128:
                    raise ValueError("Too many solid parts")
                it.Next()
        elif part.ShapeType() == TopAbs_SOLID and BRepCheck_Analyzer(part).IsValid():
            if not volume(part) > 0:
                raise ValueError("Invalid solid orientation")
            result = part if result is None else boolean(BRepAlgoAPI_Fuse(result, part))
        else:
            raise ValueError("Body includes non-solid geometry")
    if result is None:
        raise ValueError("No solids")
    return result


def read_body(element, settings, transform):
    try:
        body = geom.create_shape(settings, element)
    finally:
        diagnostics = ifcopenshell.get_log().lower()
    if (
        not isinstance(body, ifcopenshell_wrapper.serialized_element)
        or body.guid != element.GlobalId
        or body.id != element.id()
    ):
        raise ValueError("Missing or mismatched Body")
    if "[error]" in diagnostics or "failed" in diagnostics:
        raise ValueError("Incomplete Body construction")
    geometry = body.geometry
    if not isinstance(geometry, ifcopenshell_wrapper.serialization):
        raise ValueError("Expected a serialized Body")
    data = geometry.brep_data.encode("ascii")
    if len(data) > MAX_BREP_BYTES:
        raise ValueError("Oversize Body")
    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, io.BytesIO(data), BRep_Builder())
    if shape.IsNull():
        raise ValueError("Null Body")
    solid = solid_union(shape)
    if transform is not None:
        solid = BRepBuilderAPI_Transform(solid, transform, True).Shape()
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(solid, box, False, True)
    return solid, solid_bounds(box)


def solid_bounds(box: Bnd_Box) -> tuple[float, ...]:
    """Return both XYZ corners including the native tolerance gap for the spatial index."""
    if box.IsVoid() or box.IsOpen():
        raise ValueError("Invalid solid bounds")
    # OCCT 8 returns a Limits object from Get(). The corners retain XYZ ordering.
    bounds = (*box.CornerMin().Coord(), *box.CornerMax().Coord())
    if not all(map(math.isfinite, bounds)):
        raise ValueError("Invalid solid bounds")
    return bounds


def measure(a, b):
    """Distance alone cannot distinguish containment, surface contact and penetration."""
    distance = BRepExtrema_DistShapeShape(a, b)
    if not distance.IsDone() or not distance.NbSolution():
        raise ValueError("No distance solution")
    gap = distance.Value()
    points = (distance.PointOnShape1(1).Coord(), distance.PointOnShape2(1).Coord())
    if not math.isfinite(gap) or gap < 0 or abs(math.dist(*points) - gap) > KERNEL_EPS:
        raise ValueError("Inconsistent witnesses")
    result = {"gap_m": gap, "witnesses_m": points, "common_m3": 0.0, "contained": None}
    if gap > KERNEL_EPS:
        return result
    common = boolean(BRepAlgoAPI_Common(a, b))
    if not TopExp_Explorer(common, TopAbs_SOLID).More():
        return result
    overlap = volume(common)
    if not math.isfinite(overlap) or overlap <= 0:
        raise ValueError("Unresolved common volume")
    result["common_m3"] = overlap
    # Check empty solid differences, including full coincidence, without a volume heuristic.
    inside = [
        not TopExp_Explorer(boolean(BRepAlgoAPI_Cut(x, y)), TopAbs_SOLID).More()
        for x, y in ((a, b), (b, a))
    ]
    if any(inside):
        result["contained"] = "both" if all(inside) else ("reference" if inside[0] else "moving")
    return result


def load(data, request, matrix):
    if hashlib.sha256(data).hexdigest() != request["sha256"]:
        raise ValueError("Unexpected model revision")
    model = ifcopenshell.file.from_string(data.decode("ascii"))
    if model.schema_identifier != "IFC4" or ifcopenshell.get_log():
        raise ValueError("Invalid IFC input")
    settings = geom.settings()
    settings.set("use-world-coords", True)
    settings.set("context-identifiers", ["Body"])
    settings.set("iterator-output", ifcopenshell_wrapper.SERIALIZED)
    transform = None
    if matrix is not None:
        transform = gp_Trsf()
        transform.SetValues(*(v for row in matrix for v in row))
    bodies = {}
    excluded = []
    for guid in request["ids"]:
        try:
            bodies[guid] = read_body(model.by_guid(guid), settings, transform)
        except (RuntimeError, ValueError, OverflowError):
            excluded.append(guid)
    return bodies, excluded


def evaluate(first, second, margin, classes):
    tree = index.Index(properties=index.Property(dimension=3))
    rows: list[dict] = []
    try:
        ids = list(second)
        for i, guid in enumerate(ids):
            tree.insert(i, second[guid][1])
        for left, (a, bounds) in first.items():
            box = tuple(x - margin for x in bounds[:3]) + tuple(x + margin for x in bounds[3:])
            for i in sorted(tree.intersection(box)):
                right = ids[i]
                if classes and sorted([classes[0][left], classes[1][right]]) != classes[2]:
                    continue
                if len(rows) >= MAX_PAIRS:
                    return None
                try:
                    evidence = measure(a, second[right][0])
                except (RuntimeError, ValueError, OverflowError):
                    evidence = None
                rows.append({"left": left, "right": right, "evidence": evidence})
        return rows
    finally:
        tree.close()


def main():
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > 2 * 1024**3:
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, hard))
    stream = sys.stdin.buffer
    header = json.loads(stream.readline(8 * 1024**2))
    a, b = header["inputs"]
    first, excluded_a = load(stream.read(a["size"]), a, None)
    second, excluded_b = load(stream.read(b["size"]), b, header["transform"])
    classes = [a["ids"], b["ids"], header["classes"]] if header["classes"] else None
    rows = evaluate(first, second, header["margin"] + KERNEL_EPS, classes)
    print(
        json.dumps(
            {
                "backend": version("cadquery-ocp-novtk"),
                "hashes": [a["sha256"], b["sha256"]],
                "excluded": [excluded_a, excluded_b],
                "bounds": [
                    {guid: bounds for guid, (_, bounds) in bodies.items()}
                    for bodies in (first, second)
                ],
                "tested": rows,
            },
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
