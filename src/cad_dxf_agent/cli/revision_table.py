"""Inspect, approve and replay sheet revision rows offline."""

import hashlib
import sys
from pathlib import Path

from pydantic import ValidationError

from ..core.issue_revision import issue_revision, verify_issue
from ..core.native_row import check_native_row, plan_native_row, replay_native_plan
from ..core.native_table import compare_native, legacy_native, select_native
from ..core.pdf_measure import parse_evidence_json, read_evidence_json
from ..core.review import check_files, same_review
from ..core.revision_table import replay_table, review_table
from ..core.sheet_manifest import save_sidecar
from ..models.revision_table import (
    CURRENT_NATIVE_VERSION,
    FIELDS,
    Inventory,
    NativeComparison,
    NativeComparisonWithGraphics,
    NativeRowCheck,
    NativeRowPlan,
    NativeTable,
    NativeTableWithGraphics,
    NativeVersion,
    Preview,
    RevisionEntry,
    RowApproval,
    Selection,
    SetPreview,
    SetReceipt,
    Template,
    native_version,
)
from .formatters import model_json


def _line(*parts) -> None:
    """A legacy console must not report failure after a successful publication."""
    encoding = sys.stdout.encoding or "utf-8"
    text = " ".join(map(str, parts))
    print(text.encode(encoding, errors="backslashreplace").decode(encoding))


def _native(
    args, layout: str, target: str, *, version: NativeVersion = CURRENT_NATIVE_VERSION
) -> NativeTable | NativeComparison:
    def read(path) -> NativeTable:
        inventory = review_table(path, native_version=version)
        assert isinstance(inventory, Inventory)
        return select_native(inventory, layout, target)

    after = read(args.source)
    if args.original:
        return compare_native(read(args.original), after)
    return after


def _native_result(args, saved):
    if args.drawing_set or args.save_template:
        raise ValueError("Inspect the native table on its own DXF without a template or set.")
    if saved.get("kind") == "native-table-comparison" and not args.original:
        raise ValueError("Supply the original DXF with --original for comparison replay.")
    if not isinstance(saved.get("layout"), str) or not isinstance(saved.get("target"), str):
        raise ValueError("Missing native table identity.")
    version = native_version(saved.get("version"))
    actual = _native(args, saved["layout"], saved["target"], version=version)
    if saved.get("version") == 1:
        actual = legacy_native(actual)
    if not same_review(saved, actual.model_dump(mode="json")):
        raise ValueError("Native table report differs from the supplied drawing evidence.")
    return actual


def _print_native(report, verified=False):
    _line(
        "Verified" if verified else "Read-only",
        report.layout,
        "· native table",
        report.target,
        f"· {report.shape[0]} rows × {report.shape[1]} columns",
    )
    if isinstance(report, NativeComparisonWithGraphics):
        _line("Original drawing")
        for line in report.original_graphics.lines():
            _line(" ", line)
    if isinstance(report, (NativeTableWithGraphics, NativeComparisonWithGraphics)):
        if report.version == 2:
            _line("Version 2 predates typed cell inspection.")
        if report.version < 4:
            _line("This version predates the linked content check.")
        if report.version < 6:
            _line("This version predates layer plot checks.")
        _line("Current drawing")
        for line in report.graphics.lines():
            _line(" ", line)
        _line("Check external links and plotted appearance in CAD.")
    else:
        _line("Version 1 covers embedded values only. Check graphics separately.")
    if isinstance(report, NativeComparison):
        _line("Original SHA-256", report.original_sha256)
        for item in report.changes:
            _line(
                f"  R{item.row}C{item.column}",
                item.action,
                repr(item.before.label),
                "→",
                repr(item.after.label),
            )
        if not report.changes:
            _line("No embedded cell changes.")
    else:
        for number, row in enumerate(report.rows, 1):
            _line(f"  Row {number}", " · ".join(repr(cell.label) for cell in row))
    _line("DXF SHA-256", report.source_sha256)


def _print_row(report: NativeRowPlan | NativeRowCheck) -> None:
    checked = isinstance(report, NativeRowCheck)
    plan = report.plan if isinstance(report, NativeRowCheck) else report
    table = plan.original
    _line(
        "Checked returned row" if checked else "Read-only plan",
        table.layout,
        "· native table",
        table.target,
        "· row",
        plan.destination,
    )
    _line("Original DXF SHA-256", table.source_sha256)
    for n, row in enumerate(table.rows[: plan.destination - 1], 1):
        _line(f"  Row {n}", " · ".join(repr(cell.value) for cell in row))
    for column, field in enumerate(plan.columns, 1):
        _line(f"  R{plan.destination}C{column}", field, "·", repr(getattr(plan.entry, field)))
    if isinstance(report, NativeRowCheck):
        _line("Plan SHA-256", report.plan_sha256)
        _line("Returned DXF SHA-256", report.returned.source_sha256)
        _line("Four values match. Earlier rows and remaining cells are unchanged.")
    _line("Table only. Check the rest of the drawing and the plot in CAD.")


def _check_return(args):
    if (
        not args.original
        or not args.approve
        or any((args.layout, args.target, args.entry, args.drawing_set, args.save_template))
    ):
        raise ValueError("Use --check-row PLAN with --original DXF and --approve PLAN_SHA256.")
    report = check_native_row(args.original, args.source, args.check_row.read_bytes(), args.approve)
    if args.verify and not same_review(
        read_evidence_json(args.verify), report.model_dump(mode="json")
    ):
        raise ValueError("The saved row check differs from this drawing pair or plan.")
    return report


def _run(args):
    source = args.source
    check_files(args.template, args.verify, args.check_row)
    if args.check_row:
        return _check_return(args)
    if args.approve is not None:
        raise ValueError("Use --approve only with --check-row.")
    if args.native:
        if (
            not args.layout
            or not args.target
            or any((args.verify, args.drawing_set, args.save_template))
        ):
            raise ValueError("Use --native with --layout and --target for a read-only report.")
        if args.entry:
            if args.original:
                raise ValueError("Plan a native row on the original drawing alone.")
            entry = RevisionEntry.model_validate(dict(zip(FIELDS, args.entry, strict=True)))
            return plan_native_row(source, args.layout, args.target, entry)
        return _native(args, args.layout, args.target)
    if args.verify:
        if any((args.layout, args.target, args.entry, args.row, args.template, args.detect_grid)):
            raise ValueError(
                "Verify the saved selection without supplying another mapping or entry."
            )
        saved = args.verify.read_bytes()
        data = parse_evidence_json(saved, args.verify.name)
        if isinstance(data, dict) and data.get("kind") == "native-row-plan":
            if args.original or args.drawing_set or args.save_template:
                raise ValueError("Verify the native row plan with just the original drawing.")
            plan = replay_native_plan(source, data)
            if not args.json:
                _line("Plan SHA-256", hashlib.sha256(saved).hexdigest())
            return plan
        if isinstance(data, dict) and data.get("kind") == "native-row-check":
            raise ValueError("Replay with --original, --check-row and --approve.")
        if isinstance(data, dict) and data.get("kind") in (
            "native-table",
            "native-table-comparison",
        ):
            return _native_result(args, data)
        if args.original:
            raise ValueError("Use --original only with a native table comparison.")
        verified = replay_table(source, data, drawing_set=args.drawing_set)
        if not args.json and verified.destination:
            _line("Preview SHA-256", hashlib.sha256(saved).hexdigest())
        return verified
    if args.original:
        raise ValueError("Use --original with --native or --verify.")
    if not any((args.layout, args.target, args.entry, args.row, args.template, args.detect_grid)):
        if args.drawing_set:
            raise ValueError("Use --drawing-set with a row selection or --verify.")
        return review_table(source)
    if not (
        args.layout
        and args.target
        and args.entry
        and (args.template or args.row or args.detect_grid)
    ):
        raise ValueError(
            "Provide --layout, --target, --entry and --row, --template or --detect-grid."
        )
    digest = None
    rows = args.row
    if args.detect_grid:
        target = args.target if args.target == "text" else args.target.upper()
        inventory = review_table(source)
        assert isinstance(inventory, Inventory)
        digest = inventory.source_sha256
        rows = next(
            (
                t.suggested_rows
                for t in inventory.tables
                if t.layout == args.layout and t.target == target and t.kind in ("text", "framed")
            ),
            None,
        )
        if not rows:
            raise ValueError(
                "No unique ruled grid detected. Check the sheet and map handles with --row."
            )
    template = Template.model_validate(read_evidence_json(args.template)) if args.template else None
    selection = Selection(
        layout=args.layout,
        target=target if args.detect_grid else args.target,
        rows=template.rows if template else rows,
        template_identity=template.identity if template else None,
        entry=RevisionEntry.model_validate(dict(zip(FIELDS, args.entry, strict=True))),
    )
    report = review_table(source, selection, expected=digest, drawing_set=args.drawing_set)
    if template and (isinstance(report, Inventory) or template.kind != report.kind):
        raise ValueError("Template kind does not match the selected table.")
    return report


def run_revision_table(args):
    try:
        report = _run(args)
        if args.save_template:
            if not isinstance(report, Preview) or report.template is None:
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
        print(model_json(report))
    elif isinstance(report, (NativeRowPlan, NativeRowCheck)):
        _print_row(report)
    elif isinstance(report, (NativeTable, NativeComparison)):
        _print_native(report, bool(args.verify))
    elif isinstance(report, Inventory):
        _line(f"{len(report.tables)} sources · read-only · {report.source_sha256}")
        for t in report.tables:
            if t.native:
                height, width = t.native.shape
                _line(
                    t.layout,
                    "·",
                    t.target,
                    "· native table",
                    f"· {height} × {width}",
                    "· read-only",
                )
                continue
            _line(f"{t.layout} · {t.target} · {t.block or t.kind} · {len(t.cells)} cells")
            for warning in t.problems:
                _line(f"  {warning}")
            for row in t.suggested_rows:
                _line("  --row", " ".join(row))
            for c in t.cells:
                _line(f"  {c.entity} {c.handle} · {c.key} · {c.text!r} · {c.layer}", *c.problems)
    else:
        _line(
            "Verified" if args.verify else "Preview",
            report.selection.layout,
            report.selection.target,
            "· read-only",
        )
        for n, row in enumerate(report.current, 1):
            _line(f"  Row {n}", " · ".join(f"{c.handle or c.key} {c.text!r}" for c in row))
        if isinstance(report, SetPreview):
            binding = report.drawing_set
            _line(
                "Drawing set",
                binding.host,
                len(binding.drawings),
                "files",
                binding.resolved,
                "resolved",
                binding.excluded_overlays,
                "nested overlays excluded",
            )
            _line("Set SHA-256", binding.sha256)
        if report.destination:
            _line(
                f"Proposed row {report.destination}",
                " · ".join(report.selection.entry.model_dump().values()),
            )
        for problem in report.problems:
            _line(f"  Blocked · {problem}")
    return 1 if isinstance(report, Preview) and report.problems else 0


def run_issue_revision(args):
    try:
        if args.verify:
            if any(value is not None for value in (args.approve, args.reviewer, args.output)):
                raise ValueError("Verify an existing issue without new approvals or output.")
            receipt = verify_issue(args.source, args.verify, drawing_set=args.drawing_set)
        else:
            if not (args.approve and args.reviewer and args.output):
                raise ValueError(
                    "Provide --approve PREVIEW_SHA256, --reviewer NAME and --output NEW_DIRECTORY."
                )
            check_files(args.preview)
            approval = RowApproval(preview_sha256=args.approve, reviewer=args.reviewer)
            receipt = issue_revision(
                args.source,
                args.preview.read_bytes(),
                approval,
                args.output,
                drawing_set=args.drawing_set,
            )
    except (OSError, ValueError, RecursionError) as exc:
        message = (
            exc.errors(include_input=False)[0]["msg"]
            if isinstance(exc, ValidationError)
            else str(exc)
        )
        print(f"cad-analyze: {message}", file=sys.stderr)
        return 2
    if args.json:
        print(model_json(receipt))
    else:
        _line(
            "Verified" if args.verify else "Issued",
            receipt.layout,
            receipt.target,
            "row",
            receipt.row,
            "· reviewer",
            receipt.approval.reviewer,
        )
        for change in receipt.changes:
            _line(change.handle, change.tag, repr(change.before), "->", repr(change.after))
        _line("Dimensions checked", receipt.dimensions_checked)
        _line("DXF SHA-256", receipt.output_sha256)
        if isinstance(receipt, SetReceipt):
            _line("issued-set.zip SHA-256", receipt.issued_set_sha256)
    return 0


def add_revision_table_command(sub):
    issue = sub.add_parser(
        "issue-revision", help="Issue one approved ISSUE_BOX or text grid row, or verify a delivery"
    )
    issue.add_argument("source", type=Path, help="Original DXF used for the preview")
    mode = issue.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", type=Path, help="Reviewed revision-table preview JSON")
    mode.add_argument("--verify", type=Path, help="Reopen a delivery directory without writing")
    issue.add_argument("--approve", help="SHA-256 shown by revision-table --verify")
    issue.add_argument("--reviewer", help="Name to record in the approval receipt")
    issue.add_argument(
        "--output", type=Path, help="New directory for issued.dxf, preview.json and receipt.json"
    )
    issue.add_argument("--json", action="store_true", help="Print the receipt as JSON")
    issue.set_defaults(handler=run_issue_revision)

    parser = sub.add_parser(
        "revision-table", help="List title-block fields or preview a revision row without editing"
    )
    for command in (parser, issue):
        command.add_argument(
            "--drawing-set",
            type=Path,
            help="Verified portable ZIP containing the exact source DXF as host",
        )
    parser.add_argument("source", type=Path)
    parser.add_argument("--layout", help="Exact model or paper layout name")
    parser.add_argument(
        "--target", help="INSERT, frame or native table handle, or 'text' for sheet-local cells"
    )
    fields = ("REVISION", "DATE", "DESCRIPTION", "INITIALS")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--native",
        action="store_true",
        help="Inspect an ACAD_TABLE or add --entry to plan one row for entry in CAD.",
    )
    group.add_argument(
        "--check-row",
        type=Path,
        metavar="PLAN",
        help="Check a returned native row against the reviewed plan and --original drawing.",
    )
    parser.add_argument(
        "--approve",
        metavar="PLAN_SHA256",
        help="Digest of the exact native plan reviewed with --verify.",
    )
    parser.add_argument(
        "--original", type=Path, help="Earlier DXF for a native table comparison or its replay."
    )
    group.add_argument(
        "--row",
        nargs=4,
        action="append",
        metavar=fields,
        help="Four ATTRIB tags or four text handles. Repeat in issue order.",
    )
    group.add_argument(
        "--detect-grid",
        action="store_true",
        help="Use --target text for sheet text or a frame handle for a ruled revision grid.",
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
