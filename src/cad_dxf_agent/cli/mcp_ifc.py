"""Read-only IFC adapter. Alignment authority stays with the launching host."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path

from .mcp_contract import IfcClashes, IfcFederate, IfcInventory


def probe() -> dict[str, bool]:
    """Load the actual native readers only in an isolated worker."""
    result = {"inventory": False, "solids": False}
    try:
        import_module("ifcopenshell.geom")
        result["inventory"] = True
        import_module("cad_dxf_agent.bim.solid_worker")
        result["solids"] = True
    except (ImportError, OSError, RuntimeError):
        return result
    return result


def inspect_ifc(
    request: IfcInventory | IfcFederate, files: dict[str, Path], alignment: str | None
) -> tuple[dict, list[str], str]:
    from ..bim.federation import IDENTITY, federate
    from ..bim.inventory import Matrix, inventory

    if any(path.suffix.lower() != ".ifc" for path in files.values()):
        raise ValueError("Choose approved IFC4 source files.")
    if isinstance(request, IfcInventory):
        model = inventory(files["model"])
        warnings = [f"{model.review_count} elements require review."] if model.review_count else []
        return model.model_dump(mode="json"), warnings, "partial" if warnings else "complete"

    transform: Matrix = IDENTITY
    if request.frame != "shared":
        a, b, c, x, d, e, f, y, g, h, i, z = request.frame
        transform = ((a, b, c, x), (d, e, f, y), (g, h, i, z))
    reference, moving = files["reference"], files["moving"]
    if not isinstance(request, IfcClashes):
        frame = federate(reference, moving, transform=transform, confirmation=alignment)
        return frame.model_dump(mode="json"), list(frame.reasons), frame.status

    from ..bim.bcf import MANIFEST, bcf_members
    from ..bim.solids import Policy, check_solids

    policy = Policy(
        contact_m=request.contact_m,
        clearance_m=request.clearance_m,
        touch_policy=request.touch_policy,
        classes=(request.classes[0], request.classes[1]) if request.classes else None,
    )
    report = check_solids(
        reference, moving, transform=transform, confirmation=alignment, policy=policy
    )
    warnings = list(report.reasons)
    topics = None
    if report.status == "complete":
        try:
            topics = json.loads(bcf_members(report)[MANIFEST])["topics"]
        except ValueError as exc:
            # A valid measurement may still have ambiguous BCF selection IDs.
            warnings.append(str(exc))
    value = {"report": report.model_dump(mode="json"), "bcf_topics": topics}
    return value, warnings, "partial" if warnings and report.status == "complete" else report.status
