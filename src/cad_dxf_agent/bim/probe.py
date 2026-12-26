"""Isolated IFC4 proof. Only the three packaged, synthetic solids are accepted."""

from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

SAMPLES = {
    "beam.ifc": ("IfcBeam", "0DKNG2EHHHRhOaVweGCaz4"),
    "duct.ifc": ("IfcDuctSegment", "1lOdSV$qTRnwzsqMCpS5W8"),
    "clear.ifc": ("IfcDuctSegment", "1lOdSV$qTRnwzsqMCpS5W8"),
}
TOLERANCE_M = 0.001


def parse_sample(backend, name: str, data: bytes):
    model = backend.file.from_string(data.decode("ascii"))
    if model.schema != "IFC4":
        raise ValueError("The example requires IFC4")
    elements = model.by_type("IfcElement")
    if len(elements) != 1 or (elements[0].is_a(), elements[0].GlobalId) != SAMPLES[name]:
        raise ValueError(f"Unexpected identity or element count in {name}")
    if not elements[0].Representation:
        raise ValueError(f"Missing geometry in {name}")
    return model, elements[0]


def compare(geom, sources, other: str) -> list[dict]:
    tree = geom.tree(backend="opencascade.trianglebvh")
    pair = []
    # Keep both models and their iterators alive while the native tree uses them.
    iterators = []
    for name in ("beam.ifc", other):
        model, element = sources[name]
        iterator = geom.iterator(geom.settings(), model, 1, include=[element])
        iterators.append(iterator)
        if not iterator.initialize():
            raise ValueError(f"Could not evaluate {name}")
        tree.add_element(iterator.get())
        if iterator.next():
            raise ValueError(f"Unexpected additional geometry in {name}")
        pair.append(element)
    hits = tree.clash_intersection_many([pair[0]], [pair[1]], tolerance=TOLERANCE_M, check_all=True)
    findings = []
    for hit in hits:
        ids = {hit.a.get_argument(0), hit.b.get_argument(0)}
        if ids != {element.GlobalId for element in pair}:
            raise ValueError("Unexpected clash identities")
        findings.append(
            {
                "global_ids": [element.GlobalId for element in pair],
                "type": tree.get_clash_type(hit.clash_type),
                "points_m": [list(hit.p1), list(hit.p2)],
                "distance_m": hit.distance,
            }
        )
    return findings


def verify(findings: list[dict], clear: list[dict]) -> None:
    if clear or len(findings) != 1 or findings[0]["type"] != "pierce":
        raise ValueError("Expected one piercing and no intersection after raising the duct")
    hit = findings[0]
    if hit["global_ids"] != [SAMPLES[name][1] for name in ("beam.ifc", "duct.ifc")]:
        raise ValueError("Unexpected beam or duct identity")
    # The duct passes through both faces of the 400 mm wide beam.
    p, q = sorted(hit["points_m"], key=lambda point: point[1])
    if not (
        math.isclose(hit["distance_m"], 0.4, abs_tol=TOLERANCE_M)
        and math.isclose(p[1], 0.8, abs_tol=TOLERANCE_M)
        and math.isclose(q[1], 1.2, abs_tol=TOLERANCE_M)
        and all(1.899 <= x <= 2.101 and 2.699 <= z <= 2.901 for x, _, z in (p, q))
    ):
        raise ValueError("Witness points disagree with the known beam and duct")


def run() -> dict:
    backend = import_module("ifcopenshell")
    geom = import_module("ifcopenshell.geom")
    data = {name: (Path(__file__).parent / "examples" / name).read_bytes() for name in SAMPLES}
    start = time.perf_counter()
    sources = {k: parse_sample(backend, k, v) for k, v in data.items()}
    parsed = time.perf_counter()
    findings = compare(geom, sources, "duct.ifc")
    clear = compare(geom, sources, "clear.ifc")
    verify(findings, clear)
    return {
        "scope": "synthetic IFC4 example only",
        "backend": "ifcopenshell",
        "version": version("ifcopenshell"),
        "tolerance_m": TOLERANCE_M,
        "sources": {
            name: {
                "sha256": hashlib.sha256(content).hexdigest(),
                "class": SAMPLES[name][0],
                "global_id": SAMPLES[name][1],
            }
            for name, content in data.items()
        },
        "beam_vs_duct": findings,
        "beam_vs_raised_duct": clear,
        "parse_ms": round((parsed - start) * 1000, 3),
        "geometry_ms": round((time.perf_counter() - parsed) * 1000, 3),
    }


if __name__ == "__main__":
    if sys.platform == "linux":
        import resource

        # Constrain this worker only. Preserve any tighter operator limit.
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = 2 * 1024**3
        if soft == resource.RLIM_INFINITY or soft > cap:
            resource.setrlimit(resource.RLIMIT_AS, (cap, hard))
    print(json.dumps(run(), allow_nan=False))
