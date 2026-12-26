"""Script-free, offline overlays of selected world geometry and displayed PDF pages."""

from __future__ import annotations

import base64
import math
from contextlib import closing
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path

import ezdxf

from ..core.dxf_measure import _GapError, _Geometry
from ..core.pdf_measure import (
    AreaMeasurement,
    LengthMeasurement,
    read_measurement,
    verified_measurement,
)
from ..core.pdf_measure_highlights import quantity_label
from ..models.coordination import DxfSource
from ..models.dxf_measure import (
    AreaRatio,
    Areas,
    EgressPath,
    EgressRoute,
    PathLengths,
    Trace,
    Witness,
)
from ..models.engineering_rules import RuleReport

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f6f5;color:#18323d;font:16px/1.5 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:clamp(14px,4vw,46px)}
header,section{background:white;padding:22px;
margin-bottom:14px;border:1px solid #d4dfdf;border-radius:9px;overflow-wrap:anywhere}
header{background:#10394a;color:white;border:0}
h1,h2,p{margin:0 0 8px}h1{font-size:clamp(23px,4vw,38px)}
h2{font-size:19px}small{color:#96e5dc;letter-spacing:1.5px;font-weight:bold}
svg{display:block;width:100%;background:#f4f8f9;margin:12px 0}
svg *{stroke-linejoin:round;stroke-linecap:round;vector-effect:non-scaling-stroke}
.source{stroke:#5c7281;stroke-width:2;fill:none}.area{stroke:#08756c;fill:#95ded7;stroke-width:2}
.deduction{fill:#ffead0;stroke:#a04d09;stroke-width:2}.trace{stroke:#c22d52;stroke-width:4;fill:none}
.opening{stroke:#007d73;stroke-width:6}.marker{fill:#c22d52;stroke:white;stroke-width:1.5}
.ref{stroke:#085cb0;stroke-width:2;stroke-dasharray:5 4;fill:none}
svg [tabindex]:focus,svg [tabindex]:hover{stroke:#1c16bd;stroke-width:5}
ul{margin:6px 0;padding-left:20px}
.rule{border-left:4px solid #617784;padding-left:14px;margin:16px 0}
.pass{border-color:#007d73}.fail,.needs_review{border-color:#c22d52}code{font-size:13px}
@media print{body{background:white;font-size:12px}header{background:white;color:#18323d}
small{color:#18323d}section,.rule{break-inside:avoid}svg{max-height:44vh}}
"""


def _poly(points, style: str, label: str, closed: bool = False) -> str:
    tag = "polygon" if closed else "polyline"
    coords = " ".join(f"{x},{y}" for x, y in points)
    return (
        f'<{tag} class="{style}" points="{coords}" tabindex="0">'
        f"<title>{escape(label)}</title></{tag}>"
    )


def _pdf(root: Path) -> tuple[str, list[str]]:
    saved = read_measurement(root / "trace.json")
    with verified_measurement(saved, root / "source.pdf", root / "calibration.json") as (
        actual,
        page,
    ):
        w, h = actual.frame.width, actual.frame.height
        raw = BytesIO()
        with closing(page.render(scale=min(3, 1600 / max(w, h)), draw_annots=True)) as bitmap:
            bitmap.to_pil().convert("RGB").save(raw, format="PNG")
    encoded = base64.b64encode(raw.getvalue()).decode("ascii")
    parts = [
        f'<svg aria-label="Marked sheet" viewBox="0 0 {w} {h}">',
        f'<image width="{w}" height="{h}" preserveAspectRatio="none" '
        f'href="data:image/png;base64,{encoded}"/>',
    ]
    for entry in actual.calibrations:
        parts.append(_poly(entry.reference, "ref", "Calibration reference"))
    boundary = actual.line if isinstance(actual, LengthMeasurement) else actual.vertices
    parts.append(_poly(boundary, "trace", "Measured trace", isinstance(actual, AreaMeasurement)))
    if isinstance(actual, AreaMeasurement):
        for opening in actual.openings:
            parts.append(_poly(opening.vertices, "deduction", "Opening", True))
    return "".join(parts) + "</svg>", [
        f"Page {actual.frame.page} · {quantity_label(actual)}",
        "Red marks the trace. Dashed blue marks the scale reference. Amber marks openings.",
    ]


def _dxf(root: Path, report: RuleReport, trace: Trace) -> tuple[str, list[str]]:
    handles = [s.handle for s in report.measurement.sources if isinstance(s, DxfSource)]
    wanted = set(handles)
    entities = {
        e.dxf.handle: e
        for e in ezdxf.readfile(root / "source.dxf").modelspace()
        if e.dxf.handle in wanted
    }
    geometry = _Geometry(entities, trace.selection.elevation or 0, Decimal(1))
    measure = trace.selection.measure
    calc = trace.calculation
    unit = trace.selection.unit
    notes = ["Model space · World XY projection · Selected handles " + ", ".join(handles)]
    styles = {h: "deduction" for h in getattr(measure, "obstructions", ()) or ()}
    if isinstance(measure, AreaRatio):
        for region in (measure.numerator, measure.denominator):
            styles[region.outline] = "area"
            styles.update({h: "deduction" for h in region.voids})
    if isinstance(measure, EgressRoute):
        styles.update({o.handle: "opening" for o in measure.openings})
    paths = []
    for handle in handles:
        entity = entities.get(handle)
        if entity is not None and entity.dxftype() == "POINT":
            points = [tuple(entity.dxf.location)]
            closed = False
        elif (
            entity is not None
            and entity.dxftype() == "CIRCLE"
            and not (entity.dxf.extrusion.x or entity.dxf.extrusion.y)
        ):
            center = entity.ocs().to_wcs(entity.dxf.center)
            radius = entity.dxf.radius
            points = [
                (
                    center.x + radius * math.cos(a * math.tau / 96),
                    center.y + radius * math.sin(a * math.tau / 96),
                    center.z,
                )
                for a in range(96)
            ]
            closed = True
        else:
            try:
                points, closed = geometry.path(handle)
            except _GapError:
                notes.append(f"Handle {handle} unavailable for display.")
                continue
        paths.append((handle, points, closed, styles.get(handle, "source")))

    if isinstance(calc, Witness):
        paths.append(("Span", [calc.start, calc.end], False, "trace"))
        notes.append(f"Perpendicular span {calc.span:g} {unit} · Overlap {calc.overlap:g} {unit}")
    elif isinstance(calc, (PathLengths, EgressPath)):
        for i, leg in enumerate(calc.legs, 1):
            paths.append((f"Leg {i}", [leg.start, leg.end], False, "trace"))
            notes.append(
                f"Leg {i} · Handle {leg.handle} · {leg.projected:g} {unit} in plan · "
                f"{leg.spatial:g} {unit} in 3D"
            )
        if isinstance(calc, EgressPath):
            notes.extend(
                f"Opening {o.handle} · {o.status.replace('_', ' ')}" for o in calc.openings
            )
    elif isinstance(calc, Areas) and isinstance(measure, AreaRatio):
        for label, region, area in (
            ("Numerator", measure.numerator, calc.numerator),
            ("Denominator", measure.denominator, calc.denominator),
        ):
            notes.append(
                f"{label} {region.outline} · {area.gross:g} gross − "
                f"{sum(area.deductions):g} deducted = {area.net:g} {trace.selection.unit}²"
            )
    coords = [p for _, vertices, _, _ in paths for p in vertices]
    if not coords:
        return "<p>No displayable geometry.</p>", notes
    left, right = min(p[0] for p in coords), max(p[0] for p in coords)
    bottom, top = min(p[1] for p in coords), max(p[1] for p in coords)
    scale = 1 / max((right - left) / 880, (top - bottom) / 380, 1e-100)
    parts = ['<svg aria-label="Selected geometry in world XY" viewBox="0 0 960 460">']
    labels = []
    for label, vertices, closed, style in paths:
        xy = [
            (
                480 + (x - left - (right - left) / 2) * scale,
                230 - (y - bottom - (top - bottom) / 2) * scale,
            )
            for x, y, _ in vertices
        ]
        if len(xy) > 1:
            parts.append(_poly(xy, style, label, closed))
        if style == "trace" and math.dist(xy[0], xy[-1]) > 72:
            mx, my = (xy[0][0] + xy[-1][0]) / 2, (xy[0][1] + xy[-1][1]) / 2
            labels.append(
                f'<text x="{mx}" y="{my - 12}" text-anchor="middle" fill="#8b143a" '
                f'stroke="white" stroke-width="3" paint-order="stroke" '
                f'font-size="19" font-weight="bold">{escape(label)}</text>'
            )
        if len(xy) == 1 or style == "trace":
            for x, y in (xy[0], xy[-1]) if len(xy) > 1 else xy:
                parts.append(f'<circle class="marker" cx="{x}" cy="{y}" r="5"/>')
    parts.extend(labels)
    notes.append(
        "Red marks the measurement. Amber marks obstacles or deductions. Focus a line for its ID."
    )
    return "".join(parts) + "</svg>", notes


def render_overlay(root: Path, report: RuleReport, trace: Trace | None) -> bytes:
    measured = report.measurement
    diagram, notes = _dxf(root, report, trace) if trace else _pdf(root)
    value = "Quantity withheld" if measured.value is None else f"{measured.value} {measured.unit}"
    level = trace.selection.level if trace else report.ruleset.level
    name = measured.operation.split(".")[-1].replace("_", " ").title()
    lines = [
        f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>{escape(name)} · Project review</title><style>{_CSS}</style>
<main><header><small>INTENTCAD · PROJECT REVIEW</small>
<h1>{escape(name)} · {escape(value)}</h1>{escape(level or "Level unconfirmed")}
 · {escape(measured.policy.name)} v{escape(measured.policy.version)}</header>
<section><h2>Source geometry</h2>{diagram}<ul>"""
    ]
    for note in [measured.reason, *notes, *measured.warnings]:
        if note:
            lines.append(f"<li>{escape(note)}</li>")
    lines.append("</ul></section><section><h2>Project findings</h2>")
    for rule, finding in zip(report.ruleset.rules, report.findings, strict=True):
        reference = rule.project_spec or rule.jurisdiction or "Missing reference"
        lines.append(
            f'<div class="rule {finding.status}"><b>{escape(rule.rule_id)} · '
            f"v{escape(rule.version)} · {finding.status.replace('_', ' ').upper()}</b>"
            f"<p>{escape(reference)} · {escape(rule.section or 'Section missing')} · "
            f"{escape(rule.reviewer or 'Reviewer missing')}</p>"
            f"{rule.formula.title()} {rule.threshold if rule.threshold is not None else 'missing'} "
            f"{rule.unit or 'unit missing'} · Tolerance "
            f"{rule.tolerance if rule.tolerance is not None else 'missing'}"
            f"<br>{escape(finding.reason)}</div>"
        )
    lines.append(f"""</section><section><h2>Evidence</h2>
<p>Source SHA-256<br><code>{measured.sources[0].source_sha256}</code></p>
<p>Rules SHA-256<br><code>{report.rules_sha256}</code></p>
Use findings.json for full precision. Independent review and qualifications remain unverified.
This report provides no regulatory sign-off.</section></main></html>""")
    return "\n".join(lines).encode()
