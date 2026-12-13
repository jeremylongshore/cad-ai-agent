"""Capture and replay modelspace graphic overrides and their named DXF resources."""

from __future__ import annotations

from functools import cache

from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Textstyle

from .annotations import style_data

# Missing optional DXF tags inherit these values. A zero ACI means BYBLOCK.
ENTITY_DEFAULTS = {
    "color": 256,
    "true_color": None,
    "color_name": None,
    "linetype": "BYLAYER",
    "ltscale": 1.0,
    "lineweight": -1,
    "transparency": None,
    "invisible": 0,
}
LAYER_DEFAULTS = {
    "flags": 0,
    "color": 7,
    "true_color": None,
    "linetype": "CONTINUOUS",
    "lineweight": -3,
    "plot": 1,
}
BUILTIN_TYPES = {"BYLAYER", "BYBLOCK", "CONTINUOUS"}


def _nondefault(entity, defaults: dict) -> dict:
    result = {}
    for key, default in defaults.items():
        value = getattr(entity.dxf, key)
        if key == "linetype":
            value = value.upper()
        if key == "flags":
            value &= 7  # Frozen, frozen in new viewports, locked.
        if value != default:
            result[key] = value
    return result


def layer_properties(doc: Drawing, name: str) -> dict:
    if name not in doc.layers:
        return {}  # DXF permits entities on undeclared layers with the standard defaults.
    layer = doc.layers.get(name)
    props = _nondefault(layer, LAYER_DEFAULTS)
    if layer.has_xdata("AcCmTransparency"):
        tags = layer.get_xdata("AcCmTransparency")
        props["transparency"] = tags.get_first_value(1071)
    if layer.has_extension_dict and layer.get_vp_overrides().has_overrides():
        props["viewport_overrides"] = True
    return props


def linetype_data(doc: Drawing, name: str, scale: float) -> dict:
    if name not in doc.linetypes:
        return {"error": f"Undefined linetype {name}"}
    pattern = doc.linetypes.get(name).pattern_tags
    if pattern.is_complex_type():
        tags = []
        for code, value in pattern.tags:
            if code == 340:
                style = doc.entitydb.get(value)
                if not isinstance(style, Textstyle):
                    return {"error": f"Unresolved style in linetype {name}"}
                value = [style.dxf.name.upper(), style_data(style)]
            elif code in (40, 49, 44, 45, 46):
                value = float(f"{value * scale:.15g}")
            tags.append([code, value])
        return {"complex": tags}
    return {"pattern": [float(f"{v * scale:.15g}") for code, v in pattern.tags if code in (40, 49)]}


def appearance_reader(doc: Drawing, unit_scale: float):
    # The closures and their caches live only for this source drawing.
    layer_props = cache(lambda name: layer_properties(doc, name))
    pattern = cache(lambda name: linetype_data(doc, name, unit_scale))

    def read(entity: DXFGraphic) -> dict:
        props = _nondefault(entity, ENTITY_DEFAULTS)
        layer = layer_props(entity.dxf.layer.upper())
        layer_type = layer.get("linetype", "CONTINUOUS")
        line_type = props.get("linetype", "BYLAYER")
        types = {name: pattern(name) for name in sorted({line_type, layer_type} - BUILTIN_TYPES)}
        effective = layer_type if line_type == "BYLAYER" else line_type
        if effective in types:
            scale = float(f"{props.get('ltscale', 1.0) * doc.header['$LTSCALE']:.15g}")
            if scale == 1.0:
                props.pop("ltscale", None)
            else:
                props["ltscale"] = scale
        return {k: v for k, v in (("fields", props), ("layer", layer), ("linetypes", types)) if v}

    return read


def _display(key: str, value) -> str:
    if value is None:
        return "unset"
    if key == "true_color":
        return f"#{value:06X}"
    if key == "color":
        return {0: "BYBLOCK", 256: "BYLAYER"}.get(value, f"ACI {value}")
    if key == "lineweight":
        return {-1: "BYLAYER", -2: "BYBLOCK", -3: "default"}.get(value, f"{value / 100:g} mm")
    return str(value)


def describe_appearance(old: dict, new: dict) -> str:
    fields = []
    for group, defaults, prefix in (
        ("fields", ENTITY_DEFAULTS, ""),
        ("layer", LAYER_DEFAULTS, "layer "),
    ):
        before, after = old.get(group, {}), new.get(group, {})
        for key in sorted(before.keys() | after.keys()):
            a, b = before.get(key, defaults.get(key)), after.get(key, defaults.get(key))
            if a != b:
                fields.append(
                    f"{prefix}{key.replace('_', ' ')} {_display(key, a)} → {_display(key, b)}"
                )
    before, after = old.get("linetypes", {}), new.get("linetypes", {})
    for name in sorted(before.keys() | after.keys()):
        if before.get(name) != after.get(name):
            fields.append(f"linetype definition {name}")
    return ", ".join(fields)
