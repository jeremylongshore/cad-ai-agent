"""Private one-shot IFC4 reader. Only the isolated child imports native BIM code."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from importlib import import_module
from importlib.metadata import version
from typing import Any

MAX_INPUT = 32 * 1024**2
MAX_REPORT = 16 * 1024**2
MAX_ELEMENTS = 10_000
MAX_VERTICES = 2_000_000
MAX_DEPTH = 64
UNITS = {None: ("m", 1.0), "MILLI": ("mm", 0.001), "CENTI": ("cm", 0.01)}


class InventoryError(ValueError):
    """Messages from this type contain no file contents or native diagnostics."""


def identity(entity):
    return {"global_id": entity.GlobalId, "name": entity.Name, "ifc_class": entity.is_a()}


def units(project):
    assignment = project.UnitsInContext
    lengths = (
        [u for u in assignment.Units if getattr(u, "UnitType", None) == "LENGTHUNIT"]
        if assignment
        else []
    )
    if len(lengths) != 1:
        raise InventoryError("Expected exactly one project length unit")
    unit = lengths[0]
    if not unit.is_a("IfcSIUnit") or unit.Name != "METRE" or unit.Prefix not in UNITS:
        raise InventoryError("Unsupported length unit (expected m, cm or mm)")
    return UNITS[unit.Prefix]


def axis_matrix(axis, np):
    """IFC builds an orthogonal basis by projecting the reference direction onto XY."""
    if not axis or not axis.is_a("IfcAxis2Placement3D") or not axis.Location:
        raise InventoryError("Expected a 3D local placement")
    origin = axis.Location.Coordinates
    if len(origin) != 3 or not all(map(math.isfinite, origin)):
        raise InventoryError("Invalid placement origin")
    matrix = np.eye(4)
    matrix[:3, 3] = origin
    if axis.Axis is None and axis.RefDirection is None:
        return matrix
    if axis.Axis is None or axis.RefDirection is None:
        raise InventoryError("Incomplete placement directions")

    def direction(ratios):
        if len(ratios) != 3 or not math.isfinite(norm := math.hypot(*ratios)) or not norm:
            raise InventoryError("Invalid placement direction")
        return np.array(ratios) / norm

    z = direction(axis.Axis.DirectionRatios)
    x = direction(axis.RefDirection.DirectionRatios)
    cross = np.cross(z, x)
    if math.hypot(*cross) < 1e-12:
        raise InventoryError("Parallel placement directions")
    y = direction(cross)
    matrix[:3, :3] = np.column_stack((np.cross(y, z), y, z))
    return matrix


def placement(node, scale, np):
    if node is None:
        return None
    chain = []
    seen: set[int] = set()
    while node is not None:
        if node.id() in seen or len(seen) >= MAX_DEPTH:
            raise InventoryError("Cyclic or excessively deep placement chain")
        seen.add(node.id())
        if not node.is_a("IfcLocalPlacement"):
            raise InventoryError("Unsupported placement (expected IfcLocalPlacement)")
        chain.append((node.id(), axis_matrix(node.RelativePlacement, np)))
        node = node.PlacementRelTo
    composed = np.eye(4)
    steps = []
    for step, matrix in reversed(chain):
        composed = composed @ matrix
        steps.append({"step_id": step, "matrix": matrix[:3].tolist()})
    if not np.isfinite(composed).all():
        raise InventoryError("Non-finite composed placement")
    return {
        "steps": steps,
        "matrix": composed[:3].tolist(),
        "origin_m": (composed[:3, 3] * scale).tolist(),
    }


def spatial_path(element, project):
    current = element
    seen: set[int] = set()
    storey = None
    while current != project:
        if current.id() in seen or len(seen) >= MAX_DEPTH:
            raise InventoryError("Cyclic or excessively deep spatial hierarchy")
        seen.add(current.id())
        if current.is_a("IfcBuildingStorey") and storey is None:
            storey = identity(current)
        parents = {r.RelatingStructure for r in getattr(current, "ContainedInStructure", ())}
        for key in ("Decomposes", "Nests"):
            parents.update(r.RelatingObject for r in getattr(current, key, ()))
        if len(parents) > 1:
            raise InventoryError("Ambiguous spatial hierarchy")
        if not parents:
            return storey, False
        current = parents.pop()
    return storey, True


def properties(element, issues):
    """Retain type and occurrence properties separately, including explicit unit references."""
    sets: list[tuple[str, Any]] = []
    for relation in element.IsDefinedBy:
        if relation.is_a("IfcRelDefinesByProperties"):
            definition = relation.RelatingPropertyDefinition
            if definition.is_a("IfcPropertySetDefinitionSet"):
                sets.extend(("instance", item) for item in definition.wrappedValue)
            else:
                sets.append(("instance", definition))
    for link in element.IsTypedBy:
        sets.extend(("type", group) for group in link.RelatingType.HasPropertySets or ())
    values = []
    for owner, group in sorted(sets, key=lambda pair: pair[1].id()):
        if not group.is_a("IfcPropertySet"):
            issues.add("Unsupported property definition: " + group.is_a())
            continue
        for prop in group.HasProperties:
            if not prop.is_a("IfcPropertySingleValue"):
                issues.add("Unsupported property: " + prop.is_a())
                continue
            nominal = prop.NominalValue
            values.append(
                {
                    "owner": owner,
                    "set_id": group.GlobalId,
                    "set_name": group.Name,
                    "name": prop.Name,
                    "value_type": nominal.is_a() if nominal is not None else None,
                    "value": nominal.wrappedValue if nominal is not None else None,
                    "unit_step_id": prop.Unit.id() if prop.Unit is not None else None,
                }
            )
    return values


def describe(element, project, digest, scale, np):
    issues: set[str] = set()
    storey, attached = spatial_path(element, project)
    transform = placement(element.ObjectPlacement, scale, np)
    shape = element.Representation
    representations = [
        {
            "step_id": rep.id(),
            "identifier": rep.RepresentationIdentifier,
            "kind": rep.RepresentationType,
            "items": [i.is_a() for i in rep.Items],
        }
        for rep in (shape.Representations if shape else ())
    ]
    if not attached:
        issues.add("No path to project")
    if storey is None:
        issues.add("No containing storey")
    if transform is None:
        issues.add("Missing placement")
    if not any(rep["identifier"] == "Body" and rep["items"] for rep in representations):
        issues.add("Missing Body representation")
    values = properties(element, issues)
    return {
        "step_id": element.id(),
        "source": {"kind": "ifc", "source_sha256": digest, "global_id": element.GlobalId},
        "ifc_class": element.is_a(),
        "name": element.Name,
        "storey": storey,
        "placement": transform,
        "representations": representations,
        "properties": values,
        "review": sorted(issues),
    }


def mesh_bounds(model, rows, transform, backend, np):
    """Measure Body meshes in SI world coordinates inside the existing process limits."""
    geom = import_module("ifcopenshell.geom")
    settings = geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    settings.set("context-identifiers", ["Body"])
    matrix = np.array(transform, dtype=float)
    remaining = MAX_VERTICES
    results = []
    for row in rows:
        element = model.by_id(row["step_id"])
        reason = None
        bounds = None
        if element.is_a("IfcFeatureElementSubtraction"):
            reason = "Subtraction feature"
        elif not row["placement"] or "No path to project" in row["review"]:
            reason = "Unavailable project placement"
        elif "Missing Body representation" in row["review"]:
            reason = "Missing Body representation"
        elif remaining <= 0:
            reason = "Model vertex budget exhausted"
        else:
            try:
                shape = geom.create_shape(settings, element)
            except RuntimeError:
                shape = None
            diagnostics = backend.get_log()
            if shape is None:
                reason = "Body tessellation unavailable"
            elif shape.id != element.id() or shape.guid != element.GlobalId:
                raise InventoryError("Geometry identity differs from IFC inventory")
            elif "[error]" in diagnostics.lower():
                reason = "Geometry backend reported an error"
            else:
                # Borrow the mesh buffer only while its native shape is alive.
                vertices = np.frombuffer(shape.geometry.verts_buffer, dtype=np.float64)
                remaining -= vertices.size // 3
                if remaining < 0:
                    reason = "Model vertex budget exhausted"
                elif not vertices.size or vertices.size % 3 or not shape.geometry.faces_buffer:
                    reason = "Body has no triangulated surface"
                else:
                    points = vertices.reshape(-1, 3) @ matrix[:, :3].T + matrix[:, 3]
                    if not np.isfinite(points).all():
                        reason = "Non-finite geometry"
                    else:
                        bounds = [points.min(axis=0).tolist(), points.max(axis=0).tolist()]
        results.append({"step_id": element.id(), "bounds_m": bounds, "exclusion": reason})
    return results


def read_inventory(data: bytes, *, transform=None) -> dict:
    if not data or len(data) > MAX_INPUT:
        raise InventoryError("Expected a non-empty IFC file up to 32 MiB")
    if not data.strip().endswith(b"END-ISO-10303-21;") or b"\x00" in data:
        raise InventoryError("Incomplete IFC STEP file")
    backend = import_module("ifcopenshell")
    np = import_module("numpy")
    backend.get_log()
    try:
        model = backend.file.from_string(data.decode("ascii"))
    except Exception:
        raise InventoryError("Invalid STEP or unsupported schema (expected IFC4)") from None
    if model.schema_identifier != "IFC4":
        raise InventoryError("Unsupported schema (expected IFC4)")
    seen = set()
    for entity in model.by_type("IfcRoot"):
        guid = entity.GlobalId
        if not guid or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}", guid):
            raise InventoryError("Invalid GlobalId")
        if guid in seen:
            raise InventoryError("Duplicate GlobalId")
        seen.add(guid)
    if backend.get_log():
        raise InventoryError("IFC parser reported malformed or duplicate records")
    projects = model.by_type("IfcProject")
    if len(projects) != 1:
        raise InventoryError("Expected exactly one IfcProject")
    project = projects[0]
    unit, scale = units(project)
    elements = model.by_type("IfcElement")
    if len(elements) > MAX_ELEMENTS:
        raise InventoryError("Inventory exceeds 10000 elements")
    digest = hashlib.sha256(data).hexdigest()
    rows = []
    size = 0
    for element in sorted(elements, key=lambda item: item.id()):
        row = describe(element, project, digest, scale, np)
        size += len(json.dumps(row, allow_nan=False))
        if size > MAX_REPORT:
            raise InventoryError("Inventory exceeds 16 MiB")
        rows.append(row)
    if backend.get_log():
        raise InventoryError("IFC parser reported incomplete records")
    flagged = sum(bool(row["review"]) for row in rows)
    report = {
        "schema_version": 1,
        "schema_id": "IFC4",
        "source_sha256": digest,
        "backend_version": version("ifcopenshell"),
        "project": identity(project),
        "unit": unit,
        "metres_per_unit": scale,
        "element_count": len(rows),
        "review_count": flagged,
        "elements": rows,
    }
    if transform is not None:
        report["geometry"] = mesh_bounds(model, rows, transform, backend, np)
    return report


def main():
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > 2 * 1024**3:
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, hard))
    try:
        transform = json.loads(sys.argv[1]) if len(sys.argv) == 2 else None
        report = read_inventory(sys.stdin.buffer.read(MAX_INPUT + 1), transform=transform)
        encoded = json.dumps(report, allow_nan=False)
        if len(encoded) > MAX_REPORT:
            raise InventoryError("Inventory exceeds 16 MiB")
    except InventoryError as exc:
        encoded = json.dumps({"error": str(exc)})
    except Exception:
        encoded = json.dumps({"error": "Malformed IFC records or unavailable BIM backend"})
    print(encoded)


if __name__ == "__main__":
    main()
