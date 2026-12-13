"""Convert reviewed world coordinates into native DXF circular geometry."""

from __future__ import annotations

import math

from ezdxf.math import OCS, Vec3


def circular_placement(world_center, normal) -> dict:
    center = Vec3(world_center)
    extrusion = Vec3(normal)
    if not all(math.isfinite(v) for v in (*center, *extrusion)) or extrusion.is_null:
        raise ValueError("Circular geometry needs a finite center and a nonzero finite normal.")
    plane = OCS(extrusion)
    return {"center": plane.from_wcs(center), "extrusion": plane.uz}


def validate_circular_dimensions(attributes: dict) -> None:
    for key in ("radius", "thickness", "start_angle", "end_angle"):
        if key in attributes and not math.isfinite(attributes[key]):
            raise ValueError(f"Circular geometry needs a finite {key}.")
    if "radius" in attributes and attributes["radius"] <= 0:
        raise ValueError("Circular geometry needs a positive radius.")


def circular_properties(kind: str, world_center, attrs: dict) -> dict:
    properties = circular_placement(world_center, attrs.get("extrusion", (0, 0, 1)))
    properties.update(radius=attrs["radius"], thickness=attrs.get("thickness", 0.0))
    if kind == "ARC":
        properties.update(start_angle=attrs["start_angle"], end_angle=attrs["end_angle"])
    validate_circular_dimensions(properties)
    return properties
