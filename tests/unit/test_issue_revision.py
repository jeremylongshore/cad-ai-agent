"""Native row approval, refusal, atomic publication and receipt replay."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import issue_revision as writer
from cad_dxf_agent.core.issue_revision import issue_revision, verify_issue
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import review_table
from cad_dxf_agent.models.config_schema import RuleConfig
from cad_dxf_agent.models.revision_table import RevisionEntry, RowApproval, Selection
from tests.fixtures.revision.dimensions.build_sheet import associate

SHEET = Path(__file__).parents[1] / "fixtures/revision/title_blocks/sheets.dxf"
ROWS = [tuple(f"{tag}_{i}" for tag in ("REV", "DATE", "DESC", "BY")) for i in range(1, 4)]
ENTRY = dict(revision="C", date="2026-12-25", description="Coordination update", initials="JD")


def approved(path=SHEET, *, layout="A-101", target="4D", rows=ROWS, **values):
    selection = Selection(
        layout=layout, target=target, rows=rows, entry=RevisionEntry(**{**ENTRY, **values})
    )
    saved = review_table(path, selection).model_dump_json(indent=2).encode()
    return saved, RowApproval(
        preview_sha256=hashlib.sha256(saved).hexdigest(), reviewer="Reviewer 1"
    )


def signatures(directory):
    return {file.name: (file.stat().st_mtime_ns, file.read_bytes()) for file in directory.iterdir()}


@pytest.mark.parametrize(
    ("layout", "target", "row", "handles"),
    [
        ("A-101", "4D", 2, ["50", "53", "56", "59"]),
        ("A-102", "5C", 3, ["60", "63", "66", "69"]),
    ],
)
def test_issue_only_four_values_and_verify_native_dimension(tmp_path, layout, target, row, handles):
    source = tmp_path / "issued before.dxf"
    doc = ezdxf.readfile(SHEET)
    dim = doc.modelspace().add_linear_dim(base=(0, 8), p1=(0, 0), p2=(75, 0))
    dim.render()
    associate(doc, dim.dimension, doc.entitydb["84"])
    doc.modelspace().add_text("AI note", dxfattribs={"layer": "AI_REV_NOTES"})
    doc.saveas(source)
    original = source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    source.write_bytes(original)
    saved, approval = approved(source, layout=layout, target=target)
    directory = tmp_path / "issued after"
    receipt = issue_revision(source, saved, approval, directory)
    assert receipt.row == row and receipt.dimensions_checked == 1
    assert [c.handle for c in receipt.changes] == handles
    assert [c.after for c in receipt.changes] == list(ENTRY.values())
    assert (directory / "preview.json").read_bytes() == saved
    delivered = (directory / "issued.dxf").read_bytes()
    assert hashlib.sha256(delivered).hexdigest() == receipt.output_sha256
    prior = original.splitlines(keepends=True)
    now = delivered.splitlines(keepends=True)
    differences = [(a, b) for a, b in zip(prior, now, strict=True) if a != b]
    assert differences == [(b"\r\n", value.encode() + b"\r\n") for value in ENTRY.values()]
    after = ezdxf.readfile(directory / "issued.dxf")
    assert after.layers.get("Seal").is_locked()
    assert after.entitydb["5B"].dxf.text == after.entitydb["6A"].dxf.text == "SEALED"
    assert after.entitydb["5F"].dxf.text == "B"
    assert after.entitydb["4F"].dxf.text == "A"
    assert after.entitydb[dim.dimension.dxf.handle].get_measurement() == 75
    assert not after.audit().errors
    before = signatures(directory)
    assert (
        issue_revision(source, saved, approval, directory)
        == verify_issue(source, directory)
        == receipt
    )
    assert signatures(directory) == before
    assert source.read_bytes() == original


def test_concurrent_retries_publish_once(tmp_path):
    saved, approval = approved()
    out = tmp_path / "delivery"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: issue_revision(SHEET, saved, approval, out), range(3)))
    assert results == [verify_issue(SHEET, out)] * 3
    assert list(tmp_path.iterdir()) == [out]
    received = out / "issued.dxf"
    again, second = approved(received)
    with pytest.raises(ReviewError, match="Duplicate revision"):
        issue_revision(received, again, second, tmp_path / "duplicate")
    assert not (tmp_path / "duplicate").exists()


@pytest.mark.parametrize("name", ["issued.dxf", "preview.json", "receipt.json"])
def test_tampered_delivery_stops_replay_and_retry(tmp_path, name):
    saved, approval = approved()
    out = tmp_path / "issue"
    issue_revision(SHEET, saved, approval, out)
    path = out / name
    path.write_bytes(path.read_bytes() + b" ")
    original = signatures(out)
    with pytest.raises(ValueError):
        verify_issue(SHEET, out)
    with pytest.raises(ReviewError, match="differs"):
        issue_revision(SHEET, saved, approval, out)
    assert signatures(out) == original


def test_reviewer_and_source_must_match_on_retry(tmp_path):
    path = tmp_path / "copy.dxf"
    path.write_bytes(SHEET.read_bytes())
    saved, approval = approved()
    out = tmp_path / "issue"
    issue_revision(path, saved, approval, out)
    original = signatures(out)
    with pytest.raises(ReviewError, match="receipt.json"):
        issue_revision(path, saved, approval.model_copy(update={"reviewer": "Another"}), out)
    path.write_bytes(path.read_bytes().replace(b"Issued for review", b"Coordination"))
    with pytest.raises(ReviewError, match="drawing changed"):
        issue_revision(path, saved, approval, out)
    assert signatures(out) == original


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("locked", "Locked layer"),
        ("definition", "locked layer"),
        ("protected", "Protected layer"),
        ("block", "Protected block"),
        ("extra", "Protected layer"),
        ("field", "Field or extended"),
        ("misplaced", "placement"),
        ("font", "text style"),
        ("blank", "exactly blank"),
        ("partial", "partially occupied"),
        ("full", "table is full"),
        ("foreign", "Externally owned"),
        ("moved", "unscaled"),
        ("missing", "three unique"),
        ("legacy", "R2007"),
        ("dynamic", "Extended or linked"),
    ],
)
def test_refuse_ineligible_sources_without_publication(tmp_path, case, reason):
    source = tmp_path / "control.dxf"
    doc = ezdxf.readfile(SHEET)
    block = doc.blocks.get("ISSUE_BOX")
    ref = doc.entitydb["4D"]
    rules = RuleConfig()
    if case == "locked":
        doc.layers.get("Sheet").lock()
    elif case == "definition":
        doc.layers.new("Office").lock()
        block.get_attdef("DATE_2").dxf.layer = "Office"
    elif case == "protected":
        doc.layers.new("TITLE")
        block.get_attdef("DESC_2").dxf.layer = "TITLE"
        rules.protected_layers = []
    elif case == "block":
        rules.protected_blocks = ["issue_box"]
    elif case == "extra":
        rules.protected_layers = ["sHeEt"]
    elif case == "field":
        ref.get_attrib("BY_2").dxf.text = "%<field>%"
    elif case == "misplaced":
        ref.get_attrib("BY_2").dxf.insert = (0, 0)
    elif case == "font":
        doc.styles.get("Standard").dxf.font = "other.shx"
    elif case == "blank":
        ref.get_attrib("BY_2").dxf.text = "  "
    elif case == "partial":
        ref.get_attrib("DATE_2").dxf.text = "2026-05-05"
    elif case == "full":
        for row in (2, 3):
            for tag in ROWS[row - 1]:
                ref.get_attrib(tag).dxf.text = str(row)
    elif case == "foreign":
        block.block.dxf.flags |= 4
    elif case == "moved":
        ref.dxf.xscale = 2
    elif case == "missing":
        block.delete_entity(block.get_attdef("BY_2"))
    elif case == "legacy":
        doc.dxfversion = "AC1018"
    elif case == "dynamic":
        block.block_record.new_extension_dict().add_dictionary("ACAD_ENHANCEDBLOCK")
    doc.saveas(source)
    original = source.read_bytes()
    saved, approval = approved(source)
    with pytest.raises(ReviewError, match=reason):
        issue_revision(source, saved, approval, tmp_path / "result", rules=rules)
    assert source.read_bytes() == original
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        (dict(description="Z" * 29), "28 characters"),
        (dict(initials="^J"), "caret"),
        (dict(revision="Ä"), "ASCII"),
        (dict(revision="a"), "Duplicate revision"),
        (
            dict(
                layout="Grid",
                target="text",
                rows=[("80", "81", "82", "83")],
            ),
            "Map both rows",
        ),
    ],
)
def test_review_only_fallback(tmp_path, options, reason):
    saved, approval = approved(**options)
    with pytest.raises(ReviewError, match=reason):
        issue_revision(SHEET, saved, approval, tmp_path / "output")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("stage", ["second-field", "readback", "receipt", "rename", "source"])
def test_injected_failure_retains_original(tmp_path, monkeypatch, stage):
    path = tmp_path / "input.dxf"
    original = SHEET.read_bytes()
    path.write_bytes(original)
    saved, approval = approved(path)
    out = tmp_path / "output"
    if stage == "second-field":
        native_open = Path.open

        def interrupted(self, *args, **kwargs):
            stream = native_open(self, *args, **kwargs)
            if self.name == "issued.dxf" and args == ("xb",):
                write = stream.write

                def fail(data):
                    if data.startswith(b"2026-12-25"):
                        raise OSError("disk full on second field")
                    return write(data)

                stream.write = fail
            return stream

        monkeypatch.setattr(Path, "open", interrupted)
    elif stage == "readback":
        patch = writer._patch

        def altered(*args):
            digest = patch(*args)
            args[1].write(b"unexpected")
            return digest

        monkeypatch.setattr(writer, "_patch", altered)
    elif stage == "source":
        check = writer._readback

        def swap(*args):
            path.write_bytes(b"newer")
            return check(*args)

        monkeypatch.setattr(writer, "_readback", swap)
    else:

        def fail(*args, **kwargs):
            raise OSError("publication failed")

        monkeypatch.setattr(Path, "rename" if stage == "rename" else "write_text", fail)
    with pytest.raises(ReviewError, match="disk full|differs|Source changed|publication failed"):
        issue_revision(path, saved, approval, out)
    assert path.read_bytes() == (b"newer" if stage == "source" else original)
    assert list(tmp_path.iterdir()) == [path]


def test_cli_approval_is_bound_to_the_exact_reviewed_file(tmp_path, capsys):
    saved, approval = approved()
    preview = tmp_path / "review.json"
    preview.write_bytes(saved)
    out = tmp_path / "Issue C"
    assert main(["revision-table", str(SHEET), "--verify", str(preview)]) == 0
    assert approval.preview_sha256 in capsys.readouterr().out
    cmd = ["issue-revision", str(SHEET)]
    request = [*cmd, "--preview", str(preview), "--output", str(out), "--reviewer", "JD"]
    assert main(request) == 2
    assert main(request + ["--approve", "0" * 64]) == 2
    approved_cmd = request + ["--approve", approval.preview_sha256]
    preview.write_bytes(saved.replace(b"Coordination update", b"Other issue"))
    assert main(approved_cmd) == 2
    assert not out.exists()
    preview.write_bytes(saved)
    assert main(approved_cmd) == 0
    capsys.readouterr()
    assert main([*cmd, "--verify", str(out), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads((out / "receipt.json").read_bytes())


@pytest.mark.parametrize("failure", ["duplicate", "owner", "wrong-tag", "incomplete"])
def test_reject_raw_ambiguity_and_truncation(tmp_path, failure):
    from io import BytesIO

    saved, approval = approved()
    record = issue_revision(SHEET, saved, approval, tmp_path / "control")
    data = SHEET.read_bytes().replace(b"\r\n", b"\n")
    if failure == "duplicate":
        data += b"  0\nATTRIB\n  5\n50\n"
    elif failure == "owner":
        data = data.replace(b"\n4D\n330\n1B\n", b"\nFF\n330\n1B\n")
    elif failure == "wrong-tag":
        data = data.replace(b"\nREV_2\n", b"\nOTHER\n")
    else:
        data += b"  0\n"
    suspect = tmp_path / "suspect.dxf"
    suspect.write_bytes(data)
    with pytest.raises(ValueError, match="Ambiguous|differs|complete"):
        writer._patch(suspect, BytesIO(), "4D", record.changes)


def test_unrelated_output_directory_and_source_never_replaced(tmp_path):
    source = tmp_path / "original.dxf"
    source.write_bytes(SHEET.read_bytes())
    saved, approval = approved()
    out = tmp_path / "work"
    out.mkdir()
    (out / "issued.dxf").write_bytes(b"preserve")
    unchanged = signatures(out)
    for dest in (source, out):
        with pytest.raises(ReviewError):
            issue_revision(source, saved, approval, dest)
    assert signatures(out) == unchanged and source.read_bytes() == SHEET.read_bytes()


def test_legacy_console_can_report_completed_issue_and_unicode_receipt(tmp_path, monkeypatch):
    import io
    import sys

    saved, approval = approved()
    preview = tmp_path / "preview.json"
    preview.write_bytes(saved)
    out = tmp_path / "Issue"
    stream = io.BytesIO()
    console = io.TextIOWrapper(stream, encoding="cp1252", write_through=True)
    monkeypatch.setattr(sys, "stdout", console)
    cmd = ["issue-revision", str(SHEET)]
    assert (
        main(
            [
                *cmd,
                "--preview",
                str(preview),
                "--approve",
                approval.preview_sha256,
                "--reviewer",
                "測定",
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert b"DXF SHA-256" in stream.getvalue()
    stream.seek(0)
    stream.truncate()
    assert main([*cmd, "--verify", str(out), "--json"]) == 0
    assert json.loads(stream.getvalue())["approval"]["reviewer"] == "測定"


@pytest.mark.parametrize(
    "part,restriction,reason",
    [
        ("reference", "nonplot", "Layer Scratch does not plot"),
        ("definition", "off", "Layer Scratch is off"),
        ("prior", "frozen", "Layer Scratch is frozen"),
        ("destination", "nonplot", "Layer Scratch does not plot"),
        ("destination", "defpoints", "does not plot"),
        ("destination", "hidden", "Hidden entity"),
    ],
)
def test_plot_exclusions_block_approval_before_any_write(tmp_path, part, restriction, reason):
    doc = ezdxf.readfile(SHEET)
    item = {
        "reference": doc.entitydb["4D"],
        "definition": doc.blocks["ISSUE_BOX"].get_attdef("REV_2"),
        "prior": doc.entitydb["4F"],
        "destination": doc.entitydb["50"],
    }[part]
    layer = doc.layers.new("Scratch")
    item.dxf.layer = "Scratch"
    if restriction == "off":
        layer.off()
    elif restriction == "frozen":
        layer.freeze()
    elif restriction == "defpoints":
        doc.layers.get("Defpoints").dxf.plot = 1
        item.dxf.layer = "dEfPoInTs"
    elif restriction == "hidden":
        item.dxf.invisible = 1
    else:
        layer.dxf.plot = 0
    path = tmp_path / "multi.dxf"
    doc.saveas(path)
    before = path.read_bytes()
    raw, approval = approved(path)
    proposal = json.loads(raw)
    assert proposal["destination"] is None and proposal["template"] is None
    assert any(reason in msg and item.dxf.handle in msg for msg in proposal["problems"])
    out = tmp_path / "issue"
    with pytest.raises(ReviewError, match=reason):
        issue_revision(path, raw, approval, out)
    assert not out.exists() and path.read_bytes() == before
    if part == "destination":
        # This layer belongs to just one instance of the shared block.
        other = approved(path, layout="A-102", target="5C")
        assert issue_revision(path, *other, out).row == 3
        assert ezdxf.readfile(out / "issued.dxf").entitydb["50"].dxf.text == ""
