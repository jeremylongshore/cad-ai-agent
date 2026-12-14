"""Offline quantity schedule with relative links to the evidence in its packet."""

from html import escape
from typing import TextIO

from ..core.takeoff_comparison import ConfirmedUnitSource, QuantityDelta
from ..core.takeoff_review import QuantityReview, reviewed_amounts


def source_page_numbers(review: QuantityReview) -> dict[str, int]:
    index = review.page_index()
    return {row.row_id: index.before_page(i) for i, row in enumerate(index.rows)}


def source_targets(before_page: int | None) -> tuple[str, str]:
    if before_page is None:
        return "before.dxf", "after.dxf"
    return f"changes.pdf#page={before_page}", f"changes.pdf#page={before_page + 1}"


def _source_cells(row: QuantityDelta, page: int | None) -> str:
    cells = []
    for i, (target, items) in enumerate(
        zip(source_targets(page), (row.before_items, row.after_items), strict=True)
    ):
        if page is not None:
            cells.append(f'<td><a href="{target}">Page {page + i}</a></td>')
        else:
            handles = dict.fromkeys(h for item in items for h in item.entity_handles)
            detail = ""
            if handles:
                detail = (
                    f"<details><summary>Model handles ({len(handles)})</summary>"
                    f"<code>{escape(', '.join(handles))}</code></details>"
                )
            cells.append(f'<td><a href="{target}">{target}</a>{detail}</td>')
    return "".join(cells)


def write_quantity_html(review: QuantityReview, stream: TextIO) -> None:
    """Render the linked packet format. Its deterministic bytes are checked on receipt."""
    stream.write("""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="cad-quantity-table-version" content="1">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Quantity review</title>
<style>
* { box-sizing: border-box; }
body {
    margin: clamp(1rem, 4vw, 3rem);
    background: white;
    color: #202b32;
    font: 1rem/1.5 system-ui, sans-serif;
}
h1 { margin: 0 0 1rem; font-size: 1.65rem; }
p { margin: .4rem 0; overflow-wrap: anywhere; }
a { color: #14547b; }
section { overflow: auto; margin-top: 1.75rem; }
table { border-collapse: collapse; width: 100%; font-variant-numeric: tabular-nums; }
th, td {
    text-align: left;
    vertical-align: top;
    padding: .5rem .65rem;
    border-bottom: 1px solid #ccd3d7;
}
thead { background: #edf2f4; }
th[colspan] { text-align: center; }
th[scope="row"] small { font-weight: normal; }
td.num { text-align: right; }
summary { cursor: pointer; }
code { overflow-wrap: anywhere; }
@media print {
    body { margin: 0; font-size: 9pt; }
    section { overflow: visible; }
    tr { break-inside: avoid; }
}
</style></head><body><h1>Quantity review</h1>
""")
    for side, source in (("Before", review.schedule.before), ("After", review.schedule.after)):
        basis = ""
        if isinstance(source, ConfirmedUnitSource):
            basis = f" · Confirmed from {escape(source.unit_confirmation.basis)}"
        stream.write(
            f'<p>{side} · <a href="{side.lower()}.dxf">{escape(source.filename)}</a> · '
            f"{escape(source.drawing_unit)}{basis}</p>\n"
        )
    stream.write(
        '<section aria-label="Quantity schedule" tabindex="0"><table><thead>\n'
        '<tr><th rowspan="2" scope="col">Scope</th><th rowspan="2" scope="col">Unit</th>'
        '<th colspan="3">Measured</th><th colspan="3">Reviewed</th>'
        '<th rowspan="2" scope="col">Decision</th><th colspan="2">Sources</th></tr>\n'
        "<tr><th>Before</th><th>After</th><th>Delta</th><th>Before</th><th>After</th><th>Delta</th>"
        "<th>Before</th><th>After</th></tr></thead><tbody>\n"
    )
    latest = review.latest()
    pages = source_page_numbers(review)
    for row in review.schedule.rows:
        action = latest.get(row.row_id)
        decision = action.decision if action and action.decision != "reopened" else "pending"
        note = f"<br>{escape(action.reviewer)}" if action else ""
        if action and action.note:
            note += f"<br>{escape(action.note)}"
        stream.write(
            f'<tr id="{escape(row.row_id)}"><th scope="row">{escape(row.scope)}'
            f"<br><small>{escape(row.category.value)} · {row.status}</small></th>"
            f"<td>{escape(row.unit)}</td>"
        )
        for value in (row.before, row.after, row.delta, *reviewed_amounts(row, action)):
            stream.write(f'<td class="num">{value if value is not None else "—"}</td>')
        stream.write(f"<td>{decision}{note}</td>{_source_cells(row, pages.get(row.row_id))}</tr>\n")
    stream.write("</tbody></table></section></body></html>\n")
