"""Capture and replay modelspace graphic overrides and their named DXF resources."""

from __future__ import annotations

import math
from contextlib import ExitStack
from functools import cache

from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic, Layer, Line, Polyline, Textstyle
from ezdxf.lldxf.const import DXF2004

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


def _layer_properties(doc: Drawing, name: str) -> dict:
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


def _linetype(doc: Drawing, name: str, scale: float) -> dict:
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
    layer_props = cache(lambda name: _layer_properties(doc, name))
    pattern = cache(lambda name: _linetype(doc, name, unit_scale))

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


def _check_fields(kind, props: dict, version: str) -> None:
    if not props:
        return
    if "ltscale" in props and not math.isfinite(props["ltscale"]):
        raise ValueError("Linetype scale must be finite.")
    for key in props:
        definition = kind.DXFATTRIBS.get(key)
        if definition is None or definition.dxfversion > version:
            raise ValueError(f"{kind.DXFTYPE} property {key} requires a newer master DXF version.")
    native = kind.new(dxfattribs=props)
    if any(getattr(native.dxf, key) != value for key, value in props.items()):
        raise ValueError(f"Invalid {kind.DXFTYPE} appearance would be changed by the DXF writer.")


def prepare_appearance(doc: Drawing, layer_name: str, record: dict, rollback: ExitStack) -> dict:
    """Resolve resources without replacing any definition already used by the master."""
    props = dict(record.get("fields", {}))
    layer = dict(record.get("layer", {}))
    types = record.get("linetypes", {})
    if props.keys() - ENTITY_DEFAULTS.keys():
        raise ValueError("Unknown entity appearance property.")
    if layer.pop("viewport_overrides", False):
        raise ValueError(f"Cannot replay viewport-specific properties of layer {layer_name}.")
    if layer_name in doc.layers and _layer_properties(doc, layer_name) != layer:
        raise ValueError(f"Layer {layer_name} has different properties in the master.")
    line_type = props.get("linetype", "BYLAYER")
    layer_type = layer.get("linetype", "CONTINUOUS")
    if types.keys() != {line_type, layer_type} - BUILTIN_TYPES:
        raise ValueError("Incomplete linetype definitions for reviewed appearance.")
    effective = layer_type if line_type == "BYLAYER" else line_type
    if effective in types:
        scale = props.get("ltscale", 1.0) / doc.header["$LTSCALE"]
        if scale != 1:
            props["ltscale"] = scale
        else:
            props.pop("ltscale", None)
    _check_fields(Line, props, doc.dxfversion)
    transparency = layer.pop("transparency", None)
    if layer.keys() - LAYER_DEFAULTS.keys():
        raise ValueError("Unknown layer appearance property.")
    _check_fields(Layer, layer, doc.dxfversion)
    if transparency is not None and doc.dxfversion < DXF2004:
        raise ValueError("Layer transparency requires a DXF R2004 or newer master.")

    for name, data in types.items():
        if "error" in data:
            raise ValueError(data["error"])
        if name in doc.linetypes:
            if _linetype(doc, name, 1.0) != data:
                raise ValueError(f"Linetype {name} has a different pattern in the master.")
        else:
            values = data.get("pattern")
            if not values or not all(math.isfinite(v) for v in values):
                raise ValueError(f"Missing or unsupported linetype definition for {name}.")
            doc.linetypes.new(name, dxfattribs={"pattern": values})
            rollback.callback(doc.linetypes.remove, name)
    if layer_name not in doc.layers:
        new = doc.layers.new(layer_name, dxfattribs=layer)
        rollback.callback(doc.layers.remove, layer_name)
        if transparency is not None:
            if "AcCmTransparency" not in doc.appids:
                doc.appids.new("AcCmTransparency")
                rollback.callback(doc.appids.remove, "AcCmTransparency")
            new.set_xdata("AcCmTransparency", [(1071, transparency)])
    return props


def set_appearance(entity: DXFGraphic, props: dict) -> None:
    # ezdxf propagates a POLYLINE linetype setter to every vertex, including vertices
    # with independent overrides. Replay only the parent and its matching child tags.
    if isinstance(entity, Polyline) and entity.dxf.linetype.upper() != props.get(
        "linetype", "BYLAYER"
    ):
        inherited = entity.dxf.linetype.upper()
        if "linetype" in props:
            independent = [
                (v, v.dxf.get("linetype"))
                for v in entity.vertices
                if v.dxf.linetype.upper() != inherited
            ]
            entity.dxf.linetype = props["linetype"]
            for vertex, value in independent:
                if value is None:
                    vertex.dxf.discard("linetype")
                else:
                    vertex.dxf.linetype = value
        else:
            for vertex in entity.vertices:
                if vertex.dxf.linetype.upper() == inherited:
                    vertex.dxf.discard("linetype")
    for key in ENTITY_DEFAULTS:
        if key in props:
            if getattr(entity.dxf, key) != props[key]:
                setattr(entity.dxf, key, props[key])
        elif entity.dxf.hasattr(key):
            # With no true_color tag, CAD displays the inherited or indexed color again.
            entity.dxf.discard(key)
