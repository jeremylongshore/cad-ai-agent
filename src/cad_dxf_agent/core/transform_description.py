"""Operator-facing descriptions of native planar transform parameters."""

from ..models.ops_schema import EditOperation, OpType

_TRANSFORM_VERBS = {
    OpType.ROTATE_ENTITY: ("Rotate", "Rotated"),
    OpType.COPY_ENTITY: ("Copy", "Copied"),
    OpType.SCALE_ENTITY: ("Scale", "Scaled"),
    OpType.MIRROR_ENTITY: ("Mirror", "Mirrored"),
}
PLANAR_TRANSFORMS = frozenset(_TRANSFORM_VERBS)


def describe_transform(op: EditOperation, target: str, *, completed: bool = False) -> str:
    """Describe a planar transform using the same reference geometry as the engine."""
    command, past = _TRANSFORM_VERBS[op.op_type]
    verb = past if completed else command
    p = op.params
    if op.op_type == OpType.ROTATE_ENTITY:
        details = f"by {p.get('angle', 0)}° about ({p.get('cx', 0)}, {p.get('cy', 0)})"
    elif op.op_type == OpType.SCALE_ENTITY:
        details = f"by {p.get('factor', 1.0)}x about ({p.get('cx', 0)}, {p.get('cy', 0)})"
    elif op.op_type == OpType.COPY_ENTITY:
        details = f"with offset ({p.get('dx', 0)}, {p.get('dy', 0)})"
    else:
        # A horizontal (X-directed) mirror line holds Y constant, and vice versa.
        axis = p.get("axis", "x")
        if axis in ("x", "y"):
            coordinate = "y" if axis == "x" else "x"
            details = f"across {coordinate}={p.get('value', 0)}"
        else:
            details = f"with invalid mirror axis {axis!r}"
    return f"{verb} {target} {details}"
