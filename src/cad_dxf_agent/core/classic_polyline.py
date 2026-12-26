"""Native records of a classic DXF planar path."""

from ezdxf.entities import Polyline


def ordinary_path(path: Polyline) -> bool:
    # Only closure and continuous linetype generation are meaningful on this chain.
    # Fitted paths may interleave generated vertices and control points.
    return (
        path.is_2d_polyline
        and not path.dxf.flags & ~(1 | 128)
        and not path.dxf.smooth_type
        and len(path.vertices) >= 2
        and all(v.is_alive and not v.dxf.flags for v in path.vertices)
    )


def vertex_handles(path: Polyline) -> tuple[str, ...]:
    """Check the chain before using an edge index for a native edit."""
    if not ordinary_path(path):
        raise ValueError("Expected an unfitted 2D POLYLINE")
    handles = []
    for vertex in path.vertices:
        # ezdxf can use the layout as owner until the first DXF write.
        if (
            vertex.dxf.owner not in (path.dxf.handle, path.dxf.owner)
            or vertex.dxf.layer != path.dxf.layer
            or not vertex.dxf.handle
            or path.doc is None
            or path.doc.entitydb.get(vertex.dxf.handle) is not vertex
        ):
            raise ValueError("Inconsistent POLYLINE vertex ownership or layer")
        handles.append(vertex.dxf.handle)
    if len(set(handles)) != len(handles):
        raise ValueError("Repeated POLYLINE vertex handle")
    return tuple(handles)


def segment_data(path: Polyline) -> list[tuple[float, float, float]]:
    return [(v.dxf.start_width, v.dxf.end_width, v.dxf.bulge) for v in path.vertices]
