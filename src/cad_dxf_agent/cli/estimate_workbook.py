"""Print-ready cost workbook with explicit caches for non-calculating readers."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from textwrap import wrap

from ..core.priced_takeoff import Estimate
from .estimate_office import exclusions, handles
from .quantity_table import source_page_numbers

_NAVY = "#152E46"
_TEAL = "#006C69"
_PAPER = "#EDF5F6"
_ALERT = "#9A400D"


def _number(value: Decimal) -> float:
    # A spreadsheet cell cannot represent an arbitrary-precision decimal.
    if Decimal(format(value, ".15g")) != value or abs(value) >= 10**15:
        raise ValueError("Value exceeds spreadsheet precision. Keep the JSON estimate")
    return float(value)


def render_workbook(estimate: Estimate, destination: Path) -> None:
    try:
        from xlsxwriter import Workbook
    except ImportError as exc:
        raise ValueError("Install cad-dxf-agent[office] for XLSX export") from exc

    options = {"strings_to_urls": False, "strings_to_formulas": False, "in_memory": True}
    with Workbook(str(destination), options) as book:
        book.set_properties({"title": "DXF cost review", "created": datetime(2000, 1, 1)})
        _write(book, estimate)


def _write(book, estimate: Estimate) -> None:
    currency = estimate.currency
    schedule = estimate.review.schedule
    latest = estimate.review.latest()
    pages = source_page_numbers(estimate.review)

    def style(**kwargs):
        return book.add_format(
            {
                "font_name": "Calibri",
                "font_size": 10,
                "valign": "vcenter",
                "font_color": _NAVY,
                **kwargs,
            }
        )

    title = style(font_color="white", bg_color=_NAVY, bold=True, font_size=15, indent=1)
    header = style(font_color="white", bg_color=_TEAL, bold=True, text_wrap=True, indent=1)
    text = style(text_wrap=True, indent=1)
    link = style(font_color=_TEAL, underline=1, bold=True, indent=1)
    alert = style(font_color=_ALERT, bg_color="#FFF1DE", bold=True, text_wrap=True)
    money = style(num_format=f'"{currency} "#,##0.00;[Red]("{currency} "#,##0.00);"0.00"')
    qty = style(num_format="#,##0.############")
    amount = style(bold=True, bg_color=_PAPER, num_format="#,##0.00;[Red](#,##0.00);0.00")
    percent = style(num_format="0.00##%")
    sheets = []

    def sheet(name, heading, headers, widths):
        ws = book.add_worksheet(name)
        sheets.append((ws, len(widths)))
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_paper(9)
        ws.set_margins(0.3, 0.3, 0.55, 0.55)
        ws.set_footer("&LIntentCAD   /   &A&R&P of &N")
        ws.set_tab_color(_TEAL if name != "Exclusions" else _ALERT)
        ws.fit_to_pages(1, 0)
        ws.freeze_panes(3, 1)
        ws.repeat_rows(0, 2)
        ws.set_row(0, 32)
        ws.set_row(1, 22)
        ws.set_row(2, 28)
        ws.merge_range(0, 0, 0, len(widths) - 1, heading, title)
        ws.merge_range(
            1,
            0,
            1,
            len(widths) - 1,
            f"{estimate.policy.as_of}   /   {currency}   /   {estimate.status.upper()}   "
            f"/   {len(estimate.lines)} rows   /   {estimate.unpriced_rows} unpriced",
            text,
        )
        for col, (label, width) in enumerate(zip(headers, widths, strict=True)):
            ws.set_column(col, col, width)
            ws.write_string(2, col, label, header)
        return ws

    summary = sheet(
        "Summary",
        "01   /   DXF cost comparison",
        ["Measure", "Baseline", "Revised", "Signed change"],
        [32, 25, 25, 28],
    )
    lines = sheet(
        "Lines",
        "02   /   Reviewed quantities and cost",
        [
            "Source",
            "Scope",
            "Decision",
            "Unit",
            "Before",
            "After",
            "Quote",
            "Baseline",
            "Revised",
            "Change",
            "Detail",
        ],
        [16, 28, 15, 10, 13, 13, 14, 19, 19, 16, 13],
    )
    calc = sheet(
        "Calculation",
        "03   /   Extension in rate units",
        ["Line", "Side", "Quantity", "Unit", "Rate", "Base", "Waste", "Markup", "Amount"],
        [16, 13, 24, 11, 21, 19, 16, 16, 20],
    )
    rates = sheet(
        "Rates",
        "04   /   Selected quotes",
        ["Line", "Item code", "Quoted scope", "Unit", "Rate", "Effective", "Expires", "Source"],
        [16, 18, 27, 11, 21, 16, 16, 32],
    )
    gaps = sheet(
        "Exclusions",
        "05   /   Unpriced rows and coverage",
        ["Line or side", "Scope", "Decision", "Reason"],
        [21, 30, 20, 56],
    )
    sources = sheet(
        "Sources",
        "06   /   Model evidence and latest review",
        [
            "Line",
            "Full row ID",
            "Before handles",
            "After handles",
            "PDF pages",
            "Reviewer",
            "Note or question",
        ],
        [16, 30, 23, 23, 12, 18, 44],
    )

    def label(ws, r, c, value, fmt=text):
        if ws.write_string(r, c, value, fmt):
            raise ValueError("Text or row count exceeds XLSX limits. Keep the JSON estimate")

    def jump(ws, r, c, target, caption):
        if ws.write_url(r, c, "internal:" + target, link, caption):
            raise ValueError("Too many workbook links. Narrow the reviewed scope")

    def formula(ws, r, c, expr, value, fmt=money):
        ws.write_formula(r, c, "=" + expr, fmt, _number(value))

    def details(r, name, value):
        label(summary, r, 0, name)
        summary.merge_range(r, 1, r, 3, "", text)
        label(summary, r, 1, value)
        summary.set_row(r, 30)

    for r, (item, totals) in enumerate(
        (("Priced subtotal", estimate.priced_subtotal), ("Schedule total", estimate.total)), 3
    ):
        summary.set_row(r, 32)
        label(summary, r, 0, item)
        if totals is None:
            label(summary, r, 1, "Withheld", alert)
            continue
        for col, (letter, total_value) in enumerate(
            zip("HIJ", (totals.baseline, totals.revised, totals.delta), strict=True), 1
        ):
            formula(
                summary,
                r,
                col,
                f"ROUND(SUM(Lines!{letter}4:{letter}{3 + len(estimate.lines)}),2)",
                total_value,
            )
    details(5, "Pricing region", estimate.region)
    for r, (key, value) in enumerate(
        (
            ("Waste allowance", estimate.policy.waste_percent),
            ("Markup after waste", estimate.policy.markup_percent),
        ),
        6,
    ):
        label(summary, r, 0, key)
        summary.write_number(r, 1, float(Decimal(value) / 100), percent)
        summary.set_row(r, 22)
    for r, (key, value) in enumerate(
        (
            ("Before DXF", schedule.before.filename),
            ("Before SHA-256", schedule.before.sha256),
            ("After DXF", schedule.after.filename),
            ("After SHA-256", schedule.after.sha256),
            ("Schedule SHA-256", estimate.review.schedule_sha256),
            ("Book SHA-256", estimate.book_sha256),
            ("Map SHA-256", estimate.mapping_sha256),
        ),
        8,
    ):
        details(r, key, value)
    details(
        15,
        "Audit one line",
        "Open Lines and follow its source, rate and calculation links. "
        "Amounts use the reviewed quantities. No purchase order is implied.",
    )
    jump(summary, 16, 0, "Lines!A1", "Inspect lines")
    jump(summary, 16, 1, "Exclusions!A1", "Review exclusions")
    summary.set_row(16, 24)

    gap = 3
    source_pos = 3
    for i, line in enumerate(estimate.lines):
        r = i + 3
        n = r + 1
        row = schedule.rows[i]
        key = row.row_id
        ref = key[:10]
        q = line.reviewed_quantity
        price = line.rate.price
        ext = line.extension
        action = latest.get(key)
        for ws in (lines, rates):
            ws.set_row(r, 38)
        jump(lines, r, 0, f"Sources!A{source_pos + 1}", ref)
        for col, value in ((1, row.scope), (2, line.decision), (3, row.unit)):
            label(lines, r, col, value)
        if q:
            lines.write_number(r, 4, _number(q.baseline), qty)
            lines.write_number(r, 5, _number(q.revised), qty)
        jump(lines, r, 6, f"Rates!A{n}", line.rate.availability)
        jump(rates, r, 0, f"Lines!A{n}", ref)
        label(rates, r, 1, line.rate.binding.code or "Unmapped")
        if price:
            for c, value in (
                (2, price.scope),
                (3, price.unit),
                (5, price.effective.isoformat()),
                (6, str(price.expires or "Open")),
                (7, price.source),
            ):
                label(rates, r, c, value)
            rates.write_number(r, 4, _number(Decimal(price.rate)), qty)
        else:
            label(rates, r, 2, line.rate.availability, alert)
        if ext and price:
            start = 3 + 2 * i
            jump(lines, r, 10, f"Calculation!A{start + 1}", "Cost")
            for offset, side in enumerate(("baseline", "revised")):
                k = start + offset
                t = k + 1
                calc.set_row(k, 24)
                jump(calc, k, 0, f"Lines!A{n}", ref)
                label(calc, k, 1, side.title())
                calc.write_number(k, 2, _number(getattr(ext.rate_quantity, side)), qty)
                label(calc, k, 3, price.unit)
                formula(calc, k, 4, f"Rates!E{n}", Decimal(price.rate), qty)
                formula(calc, k, 5, f"ROUND(C{t}*E{t},2)", getattr(ext.base, side))
                formula(
                    calc, k, 6, f"ROUND(F{t}*Summary!$B$7,2)", getattr(ext.waste_allowance, side)
                )
                formula(calc, k, 7, f"ROUND((F{t}+G{t})*Summary!$B$8,2)", getattr(ext.markup, side))
                cost = getattr(ext.amount, side)
                formula(calc, k, 8, f"ROUND(SUM(F{t}:H{t}),2)", cost)
                formula(lines, r, 7 + offset, f"Calculation!I{t}", cost)
            formula(lines, r, 9, f"ROUND(I{n}-H{n},2)", ext.amount.delta, amount)
        else:
            jump(lines, r, 10, f"Exclusions!A{gap + 1}", "Review")
            label(lines, r, 9, "Unpriced", alert)
            gaps.set_row(gap, 40)
            jump(gaps, gap, 0, f"Lines!A{n}", ref)
            label(gaps, gap, 1, row.scope)
            label(gaps, gap, 2, line.decision)
            label(
                gaps,
                gap,
                3,
                "Quantity needs review" if not q else "Rate " + line.rate.availability,
                alert,
            )
            gap += 1
        page = pages.get(key)
        values = [
            key,
            handles(row, True),
            handles(row, False),
            f"{page}, {page + 1}" if page else "DXFs",
            action.reviewer if action else "",
            action.note if action else "",
        ]
        chunks = [
            [v[j : j + size] for j in range(0, len(v), size)]
            for v, size in zip(values, (64, 150, 150, 18, 110, 310), strict=True)
        ]
        for pos in range(max(map(len, chunks))):
            jump(sources, source_pos, 0, f"Lines!A{n}", ref)
            height = 4
            for c, parts in enumerate(chunks, 1):
                if pos < len(parts):
                    value = parts[pos]
                    label(sources, source_pos, c, value)
                    height = max(height, len(wrap(value, 17 if c != 6 else 35)) + value.count("\n"))
            sources.set_row(source_pos, min(400, 16 * height))
            source_pos += 1

    for side, reason in exclusions(estimate):
        label(gaps, gap, 0, side)
        label(gaps, gap, 3, reason)
        gaps.set_row(gap, 42)
        gap += 1
    if gap == 3:
        label(gaps, gap, 3, "No unpriced rows or exclusions recorded.")
    for ws, cols in sheets:
        end = max(ws.dim_rowmax, 3)
        ws.print_area(0, 0, end, cols - 1)
        if ws != summary:
            ws.autofilter(2, 0, end, cols - 1)
            ws.set_h_pagebreaks(list(range(15, end + 1, 12)))
