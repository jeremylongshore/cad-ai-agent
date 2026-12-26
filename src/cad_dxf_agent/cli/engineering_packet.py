"""Build and reproduce original-source engineering reviews offline."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.coordination import pdf_result
from ..core.dxf_measure import MeasureRequest, measure_dxf
from ..core.engineering_rules import evaluate_rules
from ..core.hand_check import blank_check, read_check, reconcile
from ..core.pdf_measure import read_evidence_json
from ..core.review import MAX_EVIDENCE, MAX_SOURCE, check_files, same_review
from ..core.sheet_manifest import new_text_output
from ..models.engineering_rules import RuleReport
from .engineering_overlay import render_overlay
from .packet import copy_packet_member, publish_packet, read_packet

_GUIDE = b"""IntentCAD   /   Project check

Obtain the original ZIP digest separately. Before extracting, run
cad-analyze review-engineering packet.zip --sha256 DIGEST
to reproduce the measurement, rules and visual overlay.

For a second calculation add --template hand.json and work from the original
drawing and specification. Use a different reviewer. Enter the calculation,
value in the indicated unit and one decision for each rule version.
Use null for an unavailable value and explain the exception.
Return the form separately with the original digest. Compare both records via
cad-analyze review-engineering packet.zip --sha256 DIGEST --hand-check hand.json

Open overlay.html offline after verification. See findings.json for the
source evidence. Escalate disagreements before relying on a result.
Neither an intact packet nor matching arithmetic establishes reviewer
identity, qualifications, design safety or regulatory compliance.
"""
_DXF = ("source.dxf", "selection.json", "rules.json")
_PDF = ("source.pdf", "trace.json", "rules.json", "calibration.json")


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _reproduce(root: Path, verify: Path | None = None) -> tuple[RuleReport, dict[str, bytes]]:
    rules = root / "rules.json"
    trace = None
    if (root / "source.dxf").exists():
        report = measure_dxf(
            MeasureRequest(
                source=root / "source.dxf",
                selection=root / "selection.json",
                rules=rules,
                verify=verify,
            )
        )
        trace = report.trace
        issued = report.result
        if not isinstance(issued, RuleReport):
            raise ValueError("A project rules file is required.")
        data = report.model_dump_json(indent=2)
    else:
        measured = pdf_result(root / "source.pdf", root / "calibration.json", root / "trace.json")
        issued = evaluate_rules(rules, measured)
        data = issued.model_dump_json(indent=2)
    generated = {
        "README.txt": _GUIDE,
        "findings.json": (data + "\n").encode(),
        "overlay.html": render_overlay(root, issued, trace),
    }
    if any(len(content) > MAX_EVIDENCE for content in generated.values()):
        raise ValueError("Generated engineering evidence exceeds the review size limit.")
    return issued, generated


def export_packet(
    output: Path,
    source: Path,
    selection: Path,
    rules: Path | None,
    *,
    calibration: Path | None = None,
    verify: Path | None = None,
) -> None:
    if rules is None or output.suffix.lower() != ".zip":
        raise ValueError("Choose --rules and a new .zip destination for the packet.")
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    check_files(source, limit=MAX_SOURCE)
    check_files(selection, rules, calibration, verify)
    with TemporaryDirectory() as temp:
        root = Path(temp)
        names = _PDF if calibration else _DXF
        inputs = (
            (source, selection, rules, calibration) if calibration else (source, selection, rules)
        )
        members: dict[str, Path | bytes] = {}
        for name, path in zip(names, inputs, strict=True):
            shutil.copyfile(path, root / name)
            members[name] = root / name
        _, generated = _reproduce(root, verify)
        publish_packet(output, {**members, **generated}, manifest="engineering")
    print(json.dumps({"packet_sha256": _digest(output)}))


def replay_packet(path: Path, digest: str) -> RuleReport:
    check_files(path, limit=MAX_SOURCE + 6 * MAX_EVIDENCE)
    with TemporaryDirectory() as temp:
        root = Path(temp)
        packet = root / "packet.zip"
        shutil.copyfile(path, packet)
        if _digest(packet) != digest:
            raise ValueError("Engineering packet differs from the supplied SHA-256.")
        with read_packet(
            packet, "engineering", require_manifest=True, max_member_bytes=MAX_SOURCE
        ) as z:
            for name in _DXF if "source.dxf" in z.namelist() else _PDF:
                limit = MAX_SOURCE if name.startswith("source.") else MAX_EVIDENCE
                copy_packet_member(z, name, root / name, max_bytes=limit)
            issued, generated = _reproduce(root)
            for name, expected in generated.items():
                if z.getinfo(name).file_size != len(expected) or z.read(name) != expected:
                    raise ValueError(
                        f"{name} differs on replay. Check inputs and renderer versions."
                    )
    return issued


def run_review(args) -> int:
    try:
        if args.template and (args.output or args.verify):
            raise ValueError("Use --template separately from comparison or verification.")
        if args.verify and not args.hand_check:
            raise ValueError("Supply --hand-check to verify a saved reconciliation.")
        check_files(args.hand_check, args.verify)
        digest = args.sha256.lower()
        issued = replay_packet(args.packet, digest)
        if args.template:
            with new_text_output(args.template) as stream:
                json.dump(blank_check(digest, issued), stream, indent=2)
                stream.write("\n")
            return 0
        result = (
            reconcile(digest, issued, read_check(args.hand_check)) if args.hand_check else issued
        )
        if args.verify and not same_review(
            read_evidence_json(args.verify), result.model_dump(mode="json")
        ):
            raise ValueError(
                "The recorded reconciliation differs from the packet or reviewer input."
            )
        rendered = result.model_dump_json(indent=2)
        if args.output:
            with new_text_output(args.output) as stream:
                stream.write(rendered + "\n")
        print(rendered)
    except (ValueError, OSError, ImportError, RecursionError) as exc:
        print(f"cad-analyze: {exc}", file=sys.stderr)
        return 2
    return 0


def add_engineering_review(sub):
    parser = sub.add_parser(
        "review-engineering", help="Replay a project check and compare a hand calculation"
    )
    parser.add_argument("packet", type=Path)
    parser.add_argument("--sha256", required=True, help="Packet digest received independently")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--template", type=Path, help="Create a blank second-review form")
    mode.add_argument("--hand-check", type=Path, help="Compare a completed second-review form")
    parser.add_argument("--output", type=Path, help="Write a new JSON report")
    parser.add_argument("--verify", type=Path, help="Reproduce a saved comparison")
    parser.set_defaults(handler=run_review)
