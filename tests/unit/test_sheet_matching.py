import hashlib
import json
from contextlib import closing

import ezdxf
import pypdfium2 as pdfium
import pytest
from fpdf import FPDF

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.comparison.sheets import match_sheets
from cad_dxf_agent.core.sheet_manifest import build_manifest


def pdf(path, marks):
    doc = FPDF(unit="pt", format=(200, 300))
    for mark in marks:
        doc.add_page()
        if mark:
            doc.set_font("Helvetica", size=15)
            doc.text(50, 62, mark)
    doc.output(path)
    return path


def label(path, output, page, field, text, region=(35, 35, 160, 80)):
    args = [
        "read-label",
        str(path),
        "--field",
        field,
        "--page",
        str(page),
        "--region",
        *map(str, region),
        "--confirm-text",
        text,
        "--output",
        str(output),
    ]
    assert main(args) == 0
    return output


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_reordered_cropped_and_inserted_sheets(tmp_path, rotation):
    before = pdf(tmp_path / "before.pdf", ["FLOOR", "ROOF", None])
    raw = pdf(tmp_path / "revision.pdf", ["ROOF", "NEW", None, "FLOOR"])
    after = tmp_path / "after.pdf"
    with pdfium.PdfDocument(raw) as doc:
        with closing(doc[0]) as page:
            page.set_cropbox(12, 16, 180, 270)
            page.set_rotation(rotation)
        doc.save(after)
    output = tmp_path / "matches.json"
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (before, after)]
    assert main(["match-sheets", str(before), str(after), "--output", str(output)]) == 0
    result = json.loads(output.read_text())
    assert [(p["before"], p["after"]) for p in result["matches"]] == [
        ("page:1", "page:4"),
        ("page:2", "page:1"),
    ]
    assert result["before_coverage"] == {"paired": 2, "total": 3}
    assert result["after_coverage"] == {"paired": 2, "total": 4}
    assert [s["sheet"] for s in result["unresolved_after"]] == ["page:2", "page:3"]
    assert result["after"]["sheets"][0]["rotation_clockwise"] == rotation
    assert result["after"]["sheets"][0]["bounds"] == [12, 16, 180, 270]
    assert [result[k]["source_sha256"] for k in ("before", "after")] == hashes
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in (before, after)] == hashes


def test_manual_pair_keeps_duplicate_title_ambiguity_visible(tmp_path):
    before = pdf(tmp_path / "before.pdf", ["A NETWORK", "B NETWORK"])
    after = pdf(tmp_path / "after.pdf", ["WEST NETWORK", "EAST NETWORK"])
    manifests = []
    for path in (before, after):
        labels = tuple(
            label(path, tmp_path / f"{path.stem}-{i}", i, "sheet_title", "NETWORK") for i in (1, 2)
        )
        manifests.append(build_manifest(path, label_files=labels))
    report = match_sheets(*manifests)
    assert not report.matches
    assert all(
        e.reason == "ambiguous_evidence"
        for e in [*report.unresolved_before, *report.unresolved_after]
    )
    assert report.shared_evidence["sheet_title:network"].after == ["page:1", "page:2"]
    reviewed = match_sheets(*manifests, pairs=[("page:1", "page:2")])
    assert len(reviewed.matches) == 1 and reviewed.matches[0].method == "reviewer"
    assert reviewed.unresolved_before[0].sheet == "page:2"
    assert reviewed.unresolved_after[0].sheet == "page:1"


def test_competing_number_and_appearance_never_choose_silently(tmp_path):
    before = pdf(tmp_path / "before.pdf", ["FIRST FLOOR", "ROOF"])
    after = pdf(tmp_path / "after.pdf", ["ROOF", "FIRST FLOOR", "GROUND"])
    manifests = []
    for path in (before, after):
        labels = tuple(
            label(path, tmp_path / f"{path.stem}-{i}", i, "sheet_number", f"A{i}") for i in (1, 2)
        )
        manifests.append(build_manifest(path, label_files=labels))
    report = match_sheets(*manifests)
    assert not report.matches
    assert {e.reason for e in report.unresolved_before} == {"conflicting_correspondences"}


def test_renumbered_sheet_and_cross_format_numbers(tmp_path, capsys):
    before = pdf(tmp_path / "before.pdf", ["A101 SITE PLAN"])
    after = pdf(tmp_path / "after.pdf", ["A201 REVISED SITE PLAN"])
    files = {}
    for path, number in [(before, "A101"), (after, "A201")]:
        files[path] = [
            label(path, tmp_path / f"{path.stem}-num", 1, "sheet_number", number),
            label(path, tmp_path / f"{path.stem}-title", 1, "sheet_title", "SITE PLAN"),
        ]
    pair = match_sheets(*(build_manifest(p, label_files=tuple(files[p])) for p in (before, after)))
    assert len(pair.matches) == 1 and pair.matches[0].evidence == ["sheet_title:site plan"]
    assert pair.matches[0].label_changes == {"sheet_number": ("A101", "A201")}
    dxf = tmp_path / "issued.dxf"
    doc = ezdxf.new()
    doc.blocks.new("BORDER")
    doc.layouts.rename("Layout1", "Roof issue")
    insert = doc.layouts.get("Roof issue").add_blockref("BORDER", (0, 0))
    insert.add_attrib("SHEET_NO", "a201")
    doc.saveas(dxf)
    capsys.readouterr()
    assert (
        main(
            ["match-sheets", str(after), str(dxf), "--before-label", str(files[after][0]), "--json"]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["matches"] == [
        {
            "before": "page:1",
            "after": "layout:Roof issue",
            "method": "automatic",
            "evidence": ["sheet_number:a201"],
            "label_changes": {},
        }
    ]
    assert report["unresolved_after"][0]["sheet"] == "layout:Model"
    assert insert.dxf.handle in report["after"]["sheets"][1]["entity_handles"]


def test_same_source_identity_and_invalid_pair_publication(tmp_path):
    path = pdf(tmp_path / "same.pdf", [None, None])
    manifest = build_manifest(path)
    report = match_sheets(manifest, manifest)
    assert [(m.before, m.after, m.evidence) for m in report.matches] == [
        ("page:1", "page:1", ["same_source_and_sheet"]),
        ("page:2", "page:2", ["same_source_and_sheet"]),
    ]
    output = tmp_path / "pairs.json"
    base = ["match-sheets", str(path), str(path), "--output", str(output)]
    assert main([*base, "--pair", "page:27", "page:2"]) == 2
    assert main([*base, "--pair", "page:1", "page:1", "--pair", "page:2", "page:1"]) == 2
    assert not output.exists()
    assert main(base) == 0
    original = output.read_bytes()
    assert main([*base, "--pair", "page:1", "page:2"]) == 2
    assert original == output.read_bytes()


def test_native_saved_revisions_keep_layout_identity_across_rename(tmp_path):
    first, second = tmp_path / "first.dxf", tmp_path / "second.dxf"
    doc = ezdxf.new()
    doc.layouts.rename("Layout1", "Original Roof")
    doc.saveas(first)
    doc.layouts.rename("Original Roof", "Revised Roof")
    doc.layouts.get("Revised Roof").add_line((10, 10), (30, 10))
    doc.saveas(second)
    old, new = build_manifest(first), build_manifest(second)
    report = match_sheets(old, new)
    assert old.drawing_fingerprint == new.drawing_fingerprint
    assert [(m.before, m.after) for m in report.matches] == [
        ("layout:Model", "layout:Model"),
        ("layout:Original Roof", "layout:Revised Roof"),
    ]
    assert (
        report.matches[1].evidence[0].startswith(f"layout_record:{old.drawing_fingerprint}/paper/")
    )
    unrelated = tmp_path / "independent.dxf"
    ezdxf.new().saveas(unrelated)
    assert not match_sheets(old, build_manifest(unrelated)).matches


@pytest.mark.parametrize("mode", ["asc", "bin"])
def test_zero_guid_does_not_create_unstable_manifest(tmp_path, mode):
    path = tmp_path / "null.dxf"
    doc = ezdxf.new()
    raw_guid = doc.header["$FINGERPRINTGUID"]
    doc.saveas(path, fmt=mode)
    original = path.read_bytes()
    altered = original.replace(raw_guid.encode(), b"{00000000-0000-0000-0000-000000000000}")
    assert altered != original
    path.write_bytes(altered)
    first = build_manifest(path)
    assert first.drawing_fingerprint is None
    assert first == build_manifest(path)


def test_lookalike_printed_pages_with_different_reviewed_numbers_abstain(tmp_path):
    a = pdf(tmp_path / "a.pdf", ["STANDARD DETAIL"])
    b = pdf(tmp_path / "b.pdf", ["STANDARD DETAIL", "FOOTING"])
    old = build_manifest(a, label_files=(label(a, tmp_path / "a.label", 1, "sheet_number", "A-1"),))
    new = build_manifest(b, label_files=(label(b, tmp_path / "b.label", 1, "sheet_number", "S-9"),))
    result = match_sheets(old, new)
    assert not result.matches
    assert result.unresolved_before[0].reason == "appearance_agrees_but_labels_differ"


def test_conflicting_labels_block_both_directions_and_stale_anchors_fail(tmp_path):
    before = pdf(tmp_path / "before.pdf", ["ROOF 1"])
    after = pdf(tmp_path / "after.pdf", ["ROOF 2"])
    labels = tuple(
        label(before, tmp_path / number, 1, "sheet_number", number) for number in ["A1", "A2"]
    )
    other = label(after, tmp_path / "after.label", 1, "sheet_number", "A1")
    old = build_manifest(before, label_files=labels)
    new = build_manifest(after, label_files=(other,))
    result = match_sheets(old, new)
    assert not result.matches
    assert result.unresolved_before[0].reason == "conflicting_sheet_labels"
    assert result.unresolved_after[0].reason == "counterpart_requires_review"
    out = tmp_path / "wrong-revision.json"
    assert (
        main(
            [
                "match-sheets",
                str(before),
                str(after),
                "--before-label",
                str(other),
                "--output",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()


def test_legacy_dxf_missing_guid_round_trips(tmp_path):
    path = tmp_path / "legacy.dxf"
    doc = ezdxf.new("R12")
    doc.modelspace().add_line((1, 2), (3, 4))
    doc.saveas(path)
    assert b"$FINGERPRINTGUID" not in path.read_bytes()
    manifest = build_manifest(path)
    assert manifest.drawing_fingerprint is None
    assert build_manifest(path) == manifest


def write_title_blocks(path, layouts):
    doc = ezdxf.new()
    doc.blocks.new("BORDER")
    doc.layouts.rename("Layout1", layouts[0][0])
    for index, (name, titles) in enumerate(layouts):
        layout = doc.layouts.new(name) if index else doc.layouts.get(name)
        for title in titles:
            block = layout.add_blockref("BORDER", (0, 0))
            block.add_attrib("sheet_title", title)
            block.add_attrib("SHEET_NO", f"A{201 + index}")
    doc.saveas(path)


def test_renumbered_pdf_and_native_title_match_in_both_directions(tmp_path, capsys):
    printed = tmp_path / "issued.pdf"
    doc = FPDF(unit="pt", format=(200, 300))
    doc.add_page()
    doc.set_font("Helvetica", size=15)
    doc.text(50, 62, "ROOF PLAN")
    doc.text(50, 112, "A101")
    doc.output(printed)
    title = label(printed, tmp_path / "title.json", 1, "sheet_title", "ROOF PLAN")
    number = label(printed, tmp_path / "number.json", 1, "sheet_number", "A101", (35, 85, 160, 125))
    native = tmp_path / "revised.dxf"
    write_title_blocks(native, [("Issue B", ["Roof Plan"])])
    assert main(["manifest", str(native)]) == 0
    assert "Title: Roof Plan" in capsys.readouterr().out

    for before, after, side, locators, change in (
        (printed, native, "--before-label", ("page:1", "layout:Issue B"), ["A101", "A201"]),
        (native, printed, "--after-label", ("layout:Issue B", "page:1"), ["A201", "A101"]),
    ):
        assert (
            main(
                [
                    "match-sheets",
                    str(before),
                    str(after),
                    side,
                    str(title),
                    side,
                    str(number),
                    "--json",
                ]
            )
            == 0
        )
        result = json.loads(capsys.readouterr().out)
        assert result["matches"] == [
            {
                "before": locators[0],
                "after": locators[1],
                "method": "automatic",
                "evidence": ["sheet_title:roof plan"],
                "label_changes": {"sheet_number": change},
            }
        ]
        assert result["before"]["source_sha256"] == hashlib.sha256(before.read_bytes()).hexdigest()
        assert result["after"]["source_sha256"] == hashlib.sha256(after.read_bytes()).hexdigest()


def test_duplicate_and_conflicting_native_titles_require_review(tmp_path):
    printed = pdf(tmp_path / "printed.pdf", ["Roof Plan"])
    title = label(printed, tmp_path / "title.json", 1, "sheet_title", "Roof Plan")
    old = build_manifest(printed, label_files=(title,))
    native = tmp_path / "layouts.dxf"
    write_title_blocks(native, [("East", ["Roof Plan"]), ("West", ["ROOF PLAN"])])
    new = build_manifest(native)
    ambiguous = match_sheets(old, new)
    assert not ambiguous.matches
    assert ambiguous.unresolved_before[0].reason == "ambiguous_evidence"
    assert ambiguous.shared_evidence["sheet_title:roof plan"].after == [
        "layout:East",
        "layout:West",
    ]
    reviewed = match_sheets(old, new, [("page:1", "layout:West")])
    assert [(m.after, m.method) for m in reviewed.matches] == [("layout:West", "reviewer")]
    assert "layout:East" in [s.sheet for s in reviewed.unresolved_after]

    write_title_blocks(native, [("Conflicted", ["Roof Plan", "Floor Plan"])])
    new = build_manifest(native)
    layout = new.sheets[1]
    assert layout.sheet_title is None
    assert layout.sheet_title_candidates == ["Floor Plan", "Roof Plan"]
    assert "conflicting_sheet_titles" in layout.review
    report = match_sheets(old, new)
    assert not report.matches
    assert report.unresolved_before[0].reason == "counterpart_requires_review"


def test_layout_manifest_without_title_fields_loads_without_inventing_evidence(tmp_path):
    native = tmp_path / "legacy.dxf"
    write_title_blocks(native, [("Roof Plan", ["Roof Plan"])])
    manifest = build_manifest(native)
    payload = manifest.model_dump()
    for sheet in payload["sheets"]:
        del sheet["sheet_title"]
        del sheet["sheet_title_candidates"]
    legacy = type(manifest).model_validate(payload)
    printed = pdf(tmp_path / "issued.pdf", ["Roof Plan"])
    title = label(printed, tmp_path / "title.json", 1, "sheet_title", "Roof Plan")
    previous = build_manifest(printed, label_files=(title,))
    assert not match_sheets(previous, legacy).matches


def test_resume_retains_labels_and_restores_or_replaces_reviewed_pairs(tmp_path):
    before = pdf(tmp_path / "issued.pdf", ["FLOOR", "DETAIL"])
    after = pdf(tmp_path / "revised.pdf", ["DETAIL B", "FLOOR B"])
    before_title = label(before, tmp_path / "old-label", 1, "sheet_title", "FLOOR")
    after_title = label(after, tmp_path / "new-label", 2, "sheet_title", "FLOOR")
    saved = tmp_path / "review.json"
    args = ["match-sheets", str(before), str(after)]
    assert (
        main(
            [
                *args,
                "--before-label",
                str(before_title),
                "--after-label",
                str(after_title),
                "--pair",
                "page:2",
                "page:1",
                "--output",
                str(saved),
            ]
        )
        == 0
    )
    original = saved.read_bytes()
    before_title.unlink()
    after_title.unlink()
    moved = before.rename(tmp_path / "copy.pdf")
    reopen = ["match-sheets", str(moved), str(after), "--resume", str(saved)]
    output = tmp_path / "copy.json"
    assert main([*reopen, "--output", str(output)]) == 0
    assert output.read_bytes() == original
    cleared = tmp_path / "cleared.json"
    assert main([*reopen, "--clear-pairs", "--output", str(cleared)]) == 0
    entries = json.loads(cleared.read_bytes())["matches"]
    assert [(m["method"], m["evidence"]) for m in entries] == [("automatic", ["sheet_title:floor"])]
    replaced = tmp_path / "replaced.json"
    assert main([*reopen, "--pair", "page:2", "page:2", "--output", str(replaced)]) == 0
    assert [(m["before"], m["after"]) for m in json.loads(replaced.read_bytes())["matches"]] == [
        ("page:2", "page:2")
    ]
    assert saved.read_bytes() == original
    assert main(["match-sheets", str(after), str(moved), "--resume", str(saved)]) == 2


@pytest.mark.parametrize(
    "change", ["coverage", "extra", "version", "transform", "evidence", "duplicate", "boolean"]
)
def test_resume_refuses_invalid_report_before_publishing_edits(tmp_path, change):
    drawing = pdf(tmp_path / "drawing.pdf", ["DETAIL"])
    report = match_sheets(build_manifest(drawing), build_manifest(drawing)).model_dump(mode="json")
    if change == "coverage":
        report["after_coverage"]["paired"] = 0
    elif change == "extra":
        report["before"]["sheets"][0]["other_evidence"] = 1
    elif change == "version":
        report["schema_version"] = 2
    elif change == "boolean":
        report["before"]["schema_version"] = True
    elif change == "transform":
        report["before"]["sheets"][0]["to_display"][0] = -1
    elif change == "evidence":
        report["matches"][0]["evidence"].clear()
    saved = tmp_path / "edited.json"
    encoded = json.dumps(report)
    if change == "duplicate":
        encoded = '{"matches": [],' + encoded[1:]
    saved.write_text(encoded)
    output = tmp_path / "output.json"
    assert (
        main(
            [
                "match-sheets",
                str(drawing),
                str(drawing),
                "--resume",
                str(saved),
                "--clear-pairs",
                "--output",
                str(output),
            ]
        )
        == 2
    )
    assert not output.exists()


def test_reopen_old_dxf_report_adds_native_title_only_after_validating_prior_evidence(tmp_path):
    # An early v1 report could only use printed PDF labels and layout records.
    before = pdf(tmp_path / "plan.pdf", ["ROOF PLAN"])
    title = label(before, tmp_path / "title.json", 1, "sheet_title", "ROOF PLAN")
    old = build_manifest(before, label_files=(title,))
    dxf = tmp_path / "roof.dxf"
    doc = ezdxf.new()
    doc.blocks.new("TITLE")
    insert = doc.layouts.get("Layout1").add_blockref("TITLE", (0, 0))
    insert.add_attrib("SHEET_TITLE", "ROOF PLAN")
    doc.saveas(dxf)
    layouts = build_manifest(dxf)
    legacy_layouts = layouts.model_copy(deep=True)
    for sheet in legacy_layouts.sheets:
        sheet.sheet_title = None
        sheet.sheet_title_candidates = []
    historic = match_sheets(old, legacy_layouts).model_dump(mode="json")
    assert historic["matches"] == []
    for sheet in historic["after"]["sheets"]:
        del sheet["sheet_title"], sheet["sheet_title_candidates"]
    saved, refreshed = tmp_path / "historic.json", tmp_path / "refreshed.json"
    saved.write_text(json.dumps(historic))
    args = ["match-sheets", str(before), str(dxf), "--resume"]
    assert main([*args, str(saved), "--output", str(refreshed)]) == 0
    assert json.loads(refreshed.read_bytes()) == match_sheets(old, layouts).model_dump(mode="json")
    assert main([*args, str(refreshed), "--json"]) == 0
    historic["after_coverage"]["total"] = 50
    saved.write_text(json.dumps(historic))
    assert main([*args, str(saved), "--json"]) == 2
