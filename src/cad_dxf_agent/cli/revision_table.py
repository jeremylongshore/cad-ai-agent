"""Inspect native sheet revisions and replay a proposed table row offline."""

import sys
from pathlib import Path

from pydantic import ValidationError

from ..core.pdf_measure import read_evidence_json
from ..core.review import check_files
from ..core.revision_table import replay_table, review_table
from ..core.sheet_manifest import save_sidecar
from ..models.revision_table import FIELDS, Inventory, RevisionEntry, Selection, Template


def _run(args):
    source = args.source
    check_files(args.template, args.verify)
    if args.verify:
        if any((args.layout, args.target, args.entry, args.row, args.template)):
            raise ValueError(
                "Verify the saved selection without supplying another mapping or entry."
            )
        return replay_table(source, read_evidence_json(args.verify))
    if not any((args.layout, args.target, args.entry, args.row, args.template)):
        return review_table(source)
    if not (args.layout and args.target and args.entry and (args.template or args.row)):
        raise ValueError("Provide --layout, --target, --entry and either --row or --template.")
    template = Template.model_validate(read_evidence_json(args.template)) if args.template else None
    selection = Selection(
        layout=args.layout,
        target=args.target,
        rows=template.rows if template else args.row,
        template_identity=template.identity if template else None,
        entry=RevisionEntry.model_validate(dict(zip(FIELDS, args.entry, strict=True))),
    )
    report = review_table(source, selection)
    if template and (isinstance(report, Inventory) or template.kind != report.kind):
        raise ValueError("Template kind does not match the selected table.")
    return report


def run_revision_table(args):
    try:
        report = _run(args)
        if args.save_template:
            if isinstance(report, Inventory) or report.template is None:
                raise ValueError("Choose a valid mapping before saving a template.")
            if args.output and (
                args.output.resolve() == args.save_template.resolve() or args.output.exists()
            ):
                raise ValueError("Choose separate new files for the preview and template.")
            save_sidecar(report.template, args.save_template)
        if args.output:
            save_sidecar(report, args.output)
    except (OSError, ValueError, RecursionError) as exc:
        detail = (
            exc.errors(include_input=False)[0]["msg"]
            if isinstance(exc, ValidationError)
            else str(exc)
        )
        print(f"cad-analyze: {detail}", file=sys.stderr)
        return 2
    if args.json:
        print(report.model_dump_json(indent=2))
    elif isinstance(report, Inventory):
        print(f"{len(report.tables)} sources · read-only · {report.source_sha256}")
        for t in report.tables:
            print(f"{t.layout} · {t.target} · {t.block or t.kind} · {len(t.cells)} cells")
            for warning in t.problems:
                print(f"  {warning}")
            for row in t.suggested_rows:
                print("  --row", " ".join(row))
            for c in t.cells:
                print(f"  {c.entity} {c.handle} · {c.key} · {c.text!r} · {c.layer}", *c.problems)
    else:
        print(
            "Verified" if args.verify else "Preview",
            report.selection.layout,
            report.selection.target,
            "· read-only",
        )
        for n, row in enumerate(report.current, 1):
            print(f"  Row {n}", " · ".join(f"{c.handle} {c.text!r}" for c in row))
        if report.destination:
            print(
                f"Proposed row {report.destination}",
                " · ".join(report.selection.entry.model_dump().values()),
            )
        for problem in report.problems:
            print(f"  Blocked · {problem}")
    return 1 if not isinstance(report, Inventory) and report.problems else 0


def add_revision_table_command(sub):
    parser = sub.add_parser(
        "revision-table", help="List title-block fields or preview a revision row without editing"
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--layout", help="Exact model or paper layout name")
    parser.add_argument(
        "--target", help="INSERT handle, native table handle or 'text' for sheet-local cells"
    )
    fields = ("REVISION", "DATE", "DESCRIPTION", "INITIALS")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--row",
        nargs=4,
        action="append",
        metavar=fields,
        help="Four ATTRIB tags or four text handles. Repeat in issue order.",
    )
    group.add_argument(
        "--template", type=Path, help="Reuse a saved template on the selected instance"
    )
    parser.add_argument(
        "--entry", nargs=4, metavar=fields, help="Proposed values with a YYYY-MM-DD date"
    )
    parser.add_argument("--save-template", type=Path, help="Save the reusable field mapping")
    parser.add_argument("--output", type=Path, help="Write a new inventory or preview JSON")
    parser.add_argument("--verify", type=Path, help="Reopen a saved preview with the same drawing")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(handler=run_revision_table)
