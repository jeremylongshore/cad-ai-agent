"""Sheet visibility checks shared by revision previews, issue and native readback."""


def plot_problem(doc, name: str, invisible: int = 0) -> str | None:
    """Identify a known exclusion. Passing this check does not establish plotted appearance."""
    if name not in doc.layers:
        return f"Missing layer {name}"
    layer = doc.layers.get(name)
    if layer.is_off():
        return f"Layer {name} is off"
    if layer.is_frozen():
        return f"Layer {name} is frozen"
    if name.upper() == "DEFPOINTS" or layer.dxf.plot != 1:
        return f"Layer {name} does not plot"
    if invisible:
        return f"Hidden entity on layer {name}"
    return None


def entity_plot_problem(entity) -> str | None:
    dxf = entity.dxf
    # BLOCK headers carry a layer but have no AcDbEntity visibility flag in ezdxf.
    problem = plot_problem(entity.doc, dxf.layer, getattr(dxf, "invisible", 0))
    return f"{problem} ({entity.dxftype()} {dxf.handle})" if problem else None
