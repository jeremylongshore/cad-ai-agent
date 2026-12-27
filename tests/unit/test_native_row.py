"""One reviewed native row in a drawing returned from an external editor."""

import json
from hashlib import sha256

import pytest
from ezdxf.entities import factory
from ezdxf.lldxf.extendedtags import ExtendedTags
from ezdxf.lldxf.types import DXFTag, DXFVertex

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.native_row import check_native_row, plan_native_row
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.models.revision_table import RevisionEntry
from tests.fixtures.revision.title_blocks.build_native import ROOT, drawing, row_example
from tests.unit.test_native_table import ISSUED, NATIVE
from tests.unit.test_table_rotation import proxy

BEFORE = ROOT / "native-before.dxf"
RETURN = ROOT / "native-return.dxf"
ENTRY = RevisionEntry(revision="C", date="2026-12-26", description="Valve relocated", initials="TH")
EMPTY = ("",) * 4
HEAD = ("REV", "BY", "DATE", "DESCRIPTION")
A = ("A", "JD", "2026-10-05", "Issued for review")
B = ("B", "KP", "2026-11-14", "Pipe clearance")
C = ("C", "TH", "2026-12-26", "Valve relocated")
D = ("D", "JD", "2026-12-27", "Floor plan updated")


def plan(source=BEFORE, entry=ENTRY):
    return plan_native_row(source, "A-301", "34", entry).model_dump_json().encode()


def check(source, returned, raw):
    return check_native_row(source, returned, raw, sha256(raw).hexdigest())


def test_cli_plan_check_and_replay_bind_both_files_and_exact_plan(tmp_path, capsys):
    before = BEFORE.read_bytes()
    after = RETURN.read_bytes()
    saved, result = tmp_path / "row.json", tmp_path / "result.json"
    source = ["revision-table", str(BEFORE)]
    create = [*source, *NATIVE, "--entry", *ENTRY.model_dump().values(), "--output", str(saved)]
    assert main(create) == 0
    raw = saved.read_bytes()
    digest = sha256(raw).hexdigest()
    assert main([*source, "--verify", str(saved)]) == 0
    output = capsys.readouterr().out
    assert f"Plan SHA-256 {digest}" in output
    assert "R5C2 initials · 'TH'" in output and "R5C3 date · '2026-12-26'" in output

    cmd = ["revision-table", str(RETURN), "--original", str(BEFORE), "--check-row", str(saved)]
    assert main([*cmd, "--output", str(result)]) == 2
    assert main([*cmd, "--approve", "0" * 64, "--output", str(result)]) == 2
    assert not result.exists()
    approved = [*cmd, "--approve", digest]
    assert main([*approved, "--output", str(result)]) == 0
    evidence = result.read_bytes()
    report = json.loads(evidence)
    assert report["plan_sha256"] == digest
    assert report["plan"]["original"]["source_sha256"] == sha256(before).hexdigest()
    assert report["returned"]["source_sha256"] == sha256(after).hexdigest()
    assert report["returned"]["graphics"]["block"]["checked"] == 21
    assert main([*approved, "--output", str(result)]) == 2
    assert result.read_bytes() == evidence
    replay = [*approved, "--verify", str(result)]
    assert main(replay) == 0
    report["returned"]["rows"][4][1]["value"] = "JD"
    result.write_text(json.dumps(report))
    assert main(replay) == 2
    result.write_bytes(evidence)
    saved.write_bytes(raw + b" ")
    assert main(replay) == 2
    assert BEFORE.read_bytes() == before and RETURN.read_bytes() == after


def test_even_rehashed_plan_cannot_supply_a_different_destination_or_history(tmp_path):
    raw = json.loads(plan())
    raw["destination"] = 6
    data = json.dumps(raw).encode()
    with pytest.raises(ReviewError, match="differs"):
        check(BEFORE, RETURN, data)
    altered = tmp_path / "source.dxf"
    altered.write_bytes(BEFORE.read_bytes().replace(b"Pipe clearance", b"Other history"))
    with pytest.raises(ReviewError, match="differs"):
        check(altered, RETURN, plan())


@pytest.mark.parametrize(
    "rows,reason",
    [
        ([("REV", "BY", "DATE", "DATE"), A, EMPTY], "unique"),
        ([HEAD, A, B], "full"),
        ([HEAD, A, ("B", "", "", ""), EMPTY], "partially occupied"),
        ([HEAD, A, EMPTY, B], "follows blank"),
        ([HEAD, A, A, EMPTY], "Duplicate"),
        ([HEAD, C, EMPTY], "Duplicate"),
    ],
)
def test_ambiguous_history_never_produces_a_plan(tmp_path, rows, reason):
    source = tmp_path / "history.dxf"
    drawing(history=rows).saveas(source)
    with pytest.raises(ReviewError, match=reason):
        plan(source)


@pytest.mark.parametrize(
    "rows,reason",
    [
        ([HEAD, B, A, C, EMPTY], "R3C1"),
        ([HEAD, A, B, EMPTY, C], "R5C1"),
        ([HEAD, A, B, C, D], "R6C1"),
        ([HEAD, A, B, ("C", "JD", *C[2:]), EMPTY], "initials at R5C2"),
        ([HEAD, A, B, (*C[:3], "Wrong valve"), EMPTY], "description at R5C4"),
    ],
)
def test_correct_graphics_do_not_authorize_a_different_edit(tmp_path, rows, reason):
    returned = tmp_path / "return.dxf"
    drawing(history=rows).saveas(returned)
    with pytest.raises(ReviewError, match=reason):
        check(BEFORE, returned, plan())


@pytest.mark.parametrize(
    "change,reason",
    [
        ("shared", "shares"),
        ("protected", "protected"),
        ("frozen", "frozen"),
        ("label", "block text at R3C3"),
        ("line", "grid"),
        ("shift", "placement"),
        ("position", "label moved"),
        ("field", "block"),
        ("override", "override"),
        ("mixed-flags", "R1C1"),
        ("hidden-merge", "R1C2"),
        ("proxy", "proxy"),
        ("extension", "linked"),
        ("reference", "referenced"),
    ],
)
def test_returned_content_requires_independent_checks(tmp_path, change, reason):
    doc = row_example(True)
    entity = doc.entitydb["34"]
    tags = entity.xtags.get_subclass("AcDbTable")
    if change == "shared":
        doc.modelspace().add_blockref("*T1", (0, 0))
    elif change == "protected":
        doc.layers.new("Seal")
        doc.entitydb["3C"].dxf.layer = "Seal"
    elif change == "frozen":
        doc.layers.get("Revisions").freeze()
    elif change == "label":
        doc.entitydb["3C"].text = "Stale"
    elif change == "line":
        next(iter(doc.blocks["*T1"].query("LINE"))).dxf.end = (120, 0)
    elif change == "shift":
        ref = entity.xtags.get_subclass("AcDbBlockReference")
        ref[ref.tag_index(10)] = DXFVertex(10, (26, 90, 0))
    elif change == "position":
        doc.entitydb["3C"].dxf.insert += (1, 0, 0)
    elif change == "field":
        tags.insert(tags.tag_index(301), DXFTag(344, "AB"))
    elif change == "override":
        tags[tags.tag_index(172)] = DXFTag(172, 8)
    elif change == "mixed-flags":
        tags[tags.tag_index(91, tags.tag_index(171))] = DXFTag(91, 262144)
    elif change == "hidden-merge":
        second = [i for i, t in enumerate(tags) if t.code == 302][1]
        tags[second] = DXFTag(302, "hidden")
    elif change == "proxy":
        proxy(doc, 0)
    elif change == "extension":
        entity.new_extension_dict().add_xrecord("OTHER")
    elif change == "reference":
        doc.add_xref_def("elsewhere.dxf", "X")
        doc.modelspace().add_blockref("X", (0, 0))
    path = tmp_path / "changed.dxf"
    doc.saveas(path)
    with pytest.raises(ReviewError, match=reason):
        check(BEFORE, path, plan())


def test_two_successive_issues_on_rotated_sheet_without_title(tmp_path):
    paths = []
    for i, rows in enumerate(([EMPTY, EMPTY], [C, EMPTY], [C, D])):
        doc = drawing(history=[HEAD, A, B, *rows], title=False)
        entity = doc.entitydb["34"]
        entity.xtags.get_subclass("AcDbBlockReference").append(DXFTag(50, 90.0))
        tags = entity.xtags.get_subclass("AcDbTable")
        tags[tags.tag_index(11)] = DXFVertex(11, (0, 1, 0))
        path = tmp_path / f"{i}.dxf"
        doc.saveas(path)
        paths.append(path)
    first, second, third = paths
    receipt = check(first, second, plan(first))
    assert receipt.plan.destination == 4 and receipt.returned.graphics.rotation_degrees == 90
    next_entry = RevisionEntry(revision=D[0], initials=D[1], date=D[2], description=D[3])
    assert check(second, third, plan(second, next_entry)).plan.destination == 5
    with pytest.raises(ReviewError, match="Duplicate revision"):
        plan(second)


def test_locked_legacy_sample_and_wrong_sheet_refuse(tmp_path):
    with pytest.raises(ReviewError, match="Locked"):
        plan(ISSUED)
    with pytest.raises(ReviewError, match="layout"):
        plan_native_row(BEFORE, "Model", "34", ENTRY)
    rejected = tmp_path / "invalid.json"
    assert (
        main(
            [
                "revision-table",
                str(ISSUED),
                *NATIVE,
                "--entry",
                *ENTRY.model_dump().values(),
                "--output",
                str(rejected),
            ]
        )
        == 2
    )
    assert not rejected.exists()


def test_table_style_compares_owned_data_instead_of_allocated_handle(tmp_path):
    def write(name, margin, *, map_value=3):
        doc = row_example(name != "before")
        styles = doc.rootdict["ACAD_TABLESTYLE"]
        handle = doc.entitydb.next_handle()
        style = factory.load(
            ExtendedTags.from_text(
                f"0\nTABLESTYLE\n5\n{handle}\n330\n{styles.dxf.handle}\n100\nAcDbTableStyle\n3\nStandard\n40\n{margin}\n"
            ),
            doc,
        )
        doc.entitydb.add(style)
        doc.objects.add_object(style)
        styles["Standard"] = style
        dictionary = style.new_extension_dict().dictionary
        child = doc.entitydb.next_handle()
        mapping = factory.load(
            ExtendedTags.from_text(
                f"0\nCELLSTYLEMAP\n5\n{child}\n330\n{dictionary.dxf.handle}\n"
                f"100\nAcDbCellStyleMap\n90\n{map_value}\n"
            ),
            doc,
        )
        doc.entitydb.add(mapping)
        doc.objects.add_object(mapping)
        dictionary["ACAD_ROUNDTRIP_2008_TABLESTYLE_CELLSTYLEMAP"] = mapping
        doc.entitydb["34"].xtags.get_subclass("AcDbTable").insert(1, DXFTag(342, handle))
        path = tmp_path / f"{name}.dxf"
        doc.saveas(path)
        return path, handle

    original, old = write("before", 1.5)
    after, new = write("after", 1.5)
    assert old != new
    raw = plan(original)
    assert check(original, after, raw).plan.destination == 5
    changed, _ = write("changed", 3)
    with pytest.raises(ReviewError, match="style"):
        check(original, changed, raw)
    different, _ = write("map", 1.5, map_value=4)
    with pytest.raises(ReviewError, match="style"):
        check(original, different, raw)


def test_incompatible_modes_cannot_write_a_native_result(tmp_path):
    out = tmp_path / "unverified.json"
    plan_file = tmp_path / "intent.json"
    raw = plan()
    plan_file.write_bytes(raw)
    digest = sha256(raw).hexdigest()
    command = ["revision-table", str(RETURN), "--output", str(out)]
    for unsupported in [
        ["--approve", digest, *NATIVE],
        ["--verify", str(plan_file), "--original", str(BEFORE)],
        [*NATIVE, "--original", str(BEFORE), "--entry", *ENTRY.model_dump().values()],
        ["--check-row", str(plan_file), "--approve", digest],
        [
            "--check-row",
            str(plan_file),
            "--approve",
            digest,
            "--original",
            str(BEFORE),
            "--layout",
            "Model",
        ],
    ]:
        assert main([*command, *unsupported]) == 2
        assert not out.exists()


def test_plain_revision_text_only():
    with pytest.raises(ReviewError, match="caret"):
        plan(entry=RevisionEntry(**{**ENTRY.model_dump(), "description": "Change^Ihere"}))


@pytest.mark.parametrize(
    "change",
    [
        {"char_height": 0.001},
        {"char_height": 25},
        {"width": 0.01},
        {"insert": (199.99, -49.99)},
        {"insert": (152, -49)},
        {"insert": (153, -45)},
        {"attachment_point": 9},
        {"color": 3},
        {"flow_direction": 3},
        {"layer": "Revisions"},
    ],
)
def test_matching_values_cannot_hide_a_changed_return_label(tmp_path, change):
    doc = row_example(True)
    label = next(e for e in doc.blocks["*T1"].query("MTEXT") if e.text == C[3])
    label.update_dxf_attribs(change)
    path = tmp_path / "damaged.dxf"
    doc.saveas(path)
    with pytest.raises(ReviewError, match="formatting at R5C4 against R4C4"):
        check(BEFORE, path, plan())


@pytest.mark.parametrize("history", [[], [A, B]])
def test_each_column_has_its_own_reference_even_for_the_first_issue(tmp_path, history):
    original, returned = tmp_path / "before.dxf", tmp_path / "after.dxf"
    for path, values in [(original, EMPTY), (returned, C)]:
        doc = drawing(history=[HEAD, *history, values])
        for label in doc.blocks["*T1"].query("MTEXT"):
            if label.text in ("BY", "KP", "TH"):
                label.dxf.attachment_point = 5
                label.dxf.insert = (75, label.dxf.insert.y)
                label.dxf.char_height = 2.5
        doc.saveas(path)
    raw = plan(original)
    row = 3 + len(history)
    assert check(original, returned, raw).plan.destination == row
    # Changing just the initials must still fail when the text itself matches.
    next(e for e in doc.blocks["*T1"].query("MTEXT") if e.text == "TH").dxf.char_height = 2
    doc.saveas(returned)
    with pytest.raises(ReviewError, match=f"R{row}C2 against R{row - 1}C2"):
        check(original, returned, raw)


def test_taller_return_row_keeps_relative_label_positions(tmp_path):
    original, returned = tmp_path / "before.dxf", tmp_path / "after.dxf"
    for path, last_row in [(original, EMPTY), (returned, C)]:
        doc = drawing(history=[HEAD, A, B, last_row])
        tags = doc.entitydb["34"].xtags.get_subclass("AcDbTable")
        last = max(i for i, tag in enumerate(tags) if tag.code == 141)
        tags[last] = DXFTag(141, 14.0)
        for line in doc.blocks["*T1"].query("LINE"):
            if line.dxf.start.y == -50:
                line.dxf.start = (line.dxf.start.x, -54)
            if line.dxf.end.y == -50:
                line.dxf.end = (line.dxf.end.x, -54)
        for label in doc.blocks["*T1"].query("MTEXT"):
            if label.dxf.insert.y == -45:
                label.dxf.insert = (label.dxf.insert.x, -47)
        doc.saveas(path)
    assert check(original, returned, plan(original)).plan.destination == 5
