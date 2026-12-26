"""Editable draft built only from recorded review decisions and their cost evidence."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from ..core.priced_takeoff import Amounts, Estimate
from .estimate_office import exclusions, handles
from .packet import publish_packet
from .quantity_table import source_page_numbers


def render_memo(estimate: Estimate, destination: Path) -> None:
    try:
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor
    except ImportError as exc:
        raise ValueError("Install cad-dxf-agent[office] for DOCX export") from exc

    doc = Document()
    doc.core_properties.author = "IntentCAD"
    doc.core_properties.title = "Draft quantity and cost review"
    section = doc.sections[0]
    section.left_margin = section.right_margin = Inches(0.85)
    section.top_margin = section.bottom_margin = Inches(0.9)
    section.header.paragraphs[0].add_run(
        "IntentCAD     /     ESTIMATING     /     DRAFT"
    ).bold = True
    section.footer.paragraphs[
        0
    ].text = "DRAFT    /    Confirm responses in the source review before repricing."
    teal = RGBColor.from_string("006C69")

    def field(name: str, value: str) -> None:
        para = doc.add_paragraph()
        para.paragraph_format.space_after = Pt(6)
        label = para.add_run(name + "    ")
        label.bold = True
        label.font.color.rgb = teal
        para.add_run(value)

    def amounts(cost: Amounts) -> str:
        return (
            f"{estimate.currency} {cost.baseline:,.2f} → {cost.revised:,.2f}"
            f"    /    change {cost.delta:+,.2f}"
        )

    review = estimate.review
    schedule = review.schedule
    actions = review.latest()
    pages = source_page_numbers(review)
    policy = estimate.policy
    questions = [i for i, line in enumerate(estimate.lines) if line.decision == "rfi"]
    doc.add_heading("Quantity and cost review", 0)
    field("Revision", f"{schedule.before.filename} → {schedule.after.filename}")
    field("Pricing", f"{estimate.region}    /    {policy.as_of}    /    {estimate.currency}")
    field("Allowances", f"{policy.waste_percent}% waste, then {policy.markup_percent}% markup")
    field("Schedule total", amounts(estimate.total) if estimate.total else "Withheld")
    if estimate.total is None and estimate.priced_subtotal:
        field("Priced subtotal only", amounts(estimate.priced_subtotal))
    field(
        "Scope",
        f"{len(estimate.lines)} rows    /    {estimate.unpriced_rows} unpriced    /    "
        f"{len(questions)} open RFIs",
    )
    doc.add_paragraph(
        "Only the latest decision for each row appears here. The reviewer retains authority. "
        "Editing this draft changes neither the recorded review nor the estimate."
    )
    doc.add_heading("Source drawings", 1)
    field("Before SHA-256", schedule.before.sha256)
    field("After SHA-256", schedule.after.sha256)
    field("Schedule SHA-256", review.schedule_sha256)
    for side, reason in exclusions(estimate):
        field(side, reason)

    def entry(i: int) -> None:
        row = schedule.rows[i]
        line = estimate.lines[i]
        action = actions.get(row.row_id)
        page = pages.get(row.row_id)
        doc.add_heading(f"{i + 1:02d}    /    {row.scope}", 2)
        field("Row", row.row_id)
        field("Decision", line.decision)
        if action:
            field("Reviewer", action.reviewer)
        if row.before is None or row.after is None:
            field("Measured", "Incomplete quantity")
        else:
            field("Measured", f"{row.before} → {row.after} {row.unit}")
        if line.reviewed_quantity:
            q = line.reviewed_quantity
            field("Reviewed", f"{q.baseline} → {q.revised} {row.unit}")
        price = line.rate.price
        field(
            "Rate",
            f"{price.code}    /    {price.currency} {price.rate} per {price.unit}"
            f"    /    {price.source}"
            if price
            else line.rate.availability,
        )
        field("Cost impact", amounts(line.extension.amount) if line.extension else "Unpriced")
        field("Before handles", handles(row, True))
        field("After handles", handles(row, False))
        if page:
            field("Review PDF", f"pages {page} and {page + 1}")
        if action and action.note:
            field("Question" if line.decision == "rfi" else "Review note", action.note)
        if line.decision == "rfi":
            field("Responsible party", "[Unassigned]")
            field("Response", "[Enter response and date]")
            field("Reviewer disposition", "[Awaiting review]")

    for number, i in enumerate(questions, 1):
        doc.add_heading(
            f"Open RFI    /    {number} of {len(questions)}", 1
        ).paragraph_format.page_break_before = True
        entry(i)
    remaining = [i for i, line in enumerate(estimate.lines) if line.decision != "rfi"]
    for number, i in enumerate(remaining):
        if number % 2 == 0:
            doc.add_heading("Quantity details", 1).paragraph_format.page_break_before = True
        entry(i)

    # python-docx stamps ZIP members with wall time. Normalize the package for replay.
    buffer = BytesIO()
    doc.save(buffer)
    with ZipFile(buffer) as package:
        publish_packet(destination, {name: package.read(name) for name in package.namelist()})
