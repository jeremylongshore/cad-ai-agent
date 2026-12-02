import math

import ezdxf
import numpy as np
import pytest
from ezdxf.math import Matrix44

from cad_dxf_agent.cli.main import main
from cad_dxf_agent.core.comparison.alignment import _transform_snapshots
from cad_dxf_agent.core.comparison.applier import RevisionApplier
from cad_dxf_agent.core.comparison.geometry import extract_snapshots, scale_snapshots
from cad_dxf_agent.core.comparison.revision_ops import entity_change_to_ops
from cad_dxf_agent.models.comparison_schema import (
    ApprovalDecision,
    ApprovalSet,
    ApprovalStatus,
    ChangeCategory,
    EntityChange,
    RevisionOp,
)


def replay(doc, snapshots):
    ops = []
    for index, snap in enumerate(snapshots):
        change = EntityChange(category=ChangeCategory.ADDED, revision_snapshot=snap)
        ops.extend(entity_change_to_ops(change, index))
    saved = [RevisionOp.model_validate_json(op.model_dump_json()) for op in ops]
    decisions = [ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED) for op in saved]
    return RevisionApplier(doc).apply(saved, ApprovalSet(decisions=decisions)).applied


def test_cli_preserves_annotation_placement_and_conflicting_fonts(tmp_path):
    master, revised, output = (tmp_path / f"{name}.dxf" for name in ("master", "revision", "out"))
    doc = ezdxf.new()
    style = doc.styles.new("ROOM", dxfattribs={"font": "master.ttf"})
    doc.modelspace().add_text("Existing", dxfattribs={"style": "ROOM", "insert": (0, 0)})
    doc.modelspace().add_line((1, 0), (5, 0))
    doc.saveas(master)
    style.dxf.font = "revision.ttf"
    style.set_extended_font_data("Revision", italic=True, bold=True)
    doc.modelspace().add_text(
        "FIT",
        dxfattribs={
            "style": "ROOM",
            "insert": (20, 15, 8),
            "align_point": (25, 17, 8),
            "halign": 5,
            "height": 4.5,
            "rotation": 35,
            "oblique": 8,
            "text_generation_flag": 2,
            "color": 3,
        },
    )
    raw = r"{\C1;VERIFY}\PFINISH"
    doc.modelspace().add_mtext(
        raw,
        dxfattribs={
            "style": "ROOM",
            "insert": (12, 18, 9),
            "char_height": 3,
            "width": 21,
            "attachment_point": 5,
            "line_spacing_factor": 1.4,
            "rotation": 22,
        },
    )
    doc.saveas(revised)

    assert main(["apply", str(master), str(revised), "--approve-all", "--output", str(output)]) == 1
    saved = ezdxf.readfile(output)
    existing, added = saved.modelspace().query("TEXT")
    note = saved.modelspace().query("MTEXT").first
    assert saved.styles.get(existing.dxf.style).dxf.font == "master.ttf"
    assert added.dxf.style == note.dxf.style
    copied = saved.styles.get(added.dxf.style)
    assert copied.dxf.font == "revision.ttf"
    assert copied.get_extended_font_data() == ("Revision", True, True)
    assert (added.dxf.insert, added.dxf.align_point) == ((20, 15, 8), (25, 17, 8))
    assert (added.dxf.halign, added.dxf.height, added.dxf.rotation, added.dxf.oblique) == (
        5,
        4.5,
        35,
        8,
    )
    assert (added.dxf.text_generation_flag, added.dxf.color) == (2, 3)
    assert (note.text, note.dxf.insert, note.dxf.rotation) == (raw, (12, 18, 9), 22)
    assert (
        note.dxf.char_height,
        note.dxf.width,
        note.dxf.attachment_point,
        note.dxf.line_spacing_factor,
    ) == (3, 21, 5, 1.4)


def test_portable_annotation_ops_transform_once_in_master_coordinates(tmp_path):
    doc = ezdxf.new()
    doc.styles.new("Fixed", dxfattribs={"height": 3.5})
    text = doc.modelspace().add_text(
        "X",
        dxfattribs={
            "insert": (2, 3, 4),
            "height": 3.5,
            "style": "Fixed",
            "extrusion": (0, 1, 0),
            "align_point": (3, 4, 4),
            "halign": 5,
            "rotation": 17,
        },
    )
    doc.modelspace().add_mtext(
        r"{\H4;Level}",
        dxfattribs={
            "insert": (2, 3, 4),
            "char_height": 1.5,
            "width": 10,
            "text_direction": (0, 1, 0),
        },
    )
    source = tmp_path / "source.dxf"
    doc.saveas(source)
    scaled = scale_snapshots(extract_snapshots(source), 2)
    snaps = _transform_snapshots(scaled, np.array([[0, -1], [1, 0]]), np.array([10, 20]))
    source.unlink()
    out = ezdxf.new()
    assert all(op.success for op in replay(out, snaps))
    path = tmp_path / "replay.dxf"
    out.saveas(path)
    out = ezdxf.readfile(path)
    result = out.modelspace().query("TEXT").first
    transform = Matrix44.scale(2) @ Matrix44.z_rotate(math.pi / 2) @ Matrix44.translate(10, 20, 0)
    for field in ("insert", "align_point"):
        expected = transform.transform(text.ocs().to_wcs(getattr(text.dxf, field)))
        assert result.ocs().to_wcs(getattr(result.dxf, field)).isclose(expected)
    assert result.dxf.height == pytest.approx(7)
    assert out.styles.get(result.dxf.style).dxf.height == pytest.approx(7)
    note = out.modelspace().query("MTEXT").first
    assert note.dxf.insert.isclose((4, 24, 8))
    assert note.dxf.text_direction.normalize().isclose((-1, 0, 0))
    assert (note.dxf.char_height, note.dxf.width) == (3, 20)
    assert r"\H8;" in note.text


@pytest.mark.parametrize(
    ("source_version", "target_version"),
    [
        ("R2013", "R2013"),
        ("R2013", "R2018"),
        ("R2018", "R2018"),
        ("R2018", "R2013"),
    ],
)
def test_column_layout_survives_replay_or_reports_incompatible_master(
    tmp_path, source_version, target_version
):
    source = ezdxf.new(source_version)
    source.modelspace().add_mtext_static_columns(
        ["First", "Second"], width=12, gutter_width=2, height=16
    )
    path = tmp_path / "columns.dxf"
    source.saveas(path)
    snaps = extract_snapshots(path)
    target = ezdxf.new(target_version)
    (applied,) = replay(target, snaps)
    if source_version == "R2018" and target_version == "R2013":
        assert not applied.success and "R2018" in applied.error
        assert len(target.modelspace()) == 0
        return
    assert applied.success, applied.error
    target.saveas(path)
    (note,) = ezdxf.readfile(path).modelspace().query("MTEXT")
    assert note.all_columns_raw_content() == r"First\NSecond"
    assert (
        note.columns.count,
        note.columns.width,
        note.columns.gutter_width,
        note.columns.defined_height,
    ) == (2, 12, 2, 16)


@pytest.mark.parametrize("kind", ["TEXT", "MTEXT"])
def test_legacy_annotation_payload_replays_available_elevation(kind):
    op = RevisionOp(
        op_id="legacy",
        target_handle="",
        op_type="add",
        change_index=0,
        target_layer="0",
        forward={
            "snapshot": {
                "entity_type": kind,
                "layer": "0",
                "text_content": "Note",
                "points": [{"x": 2, "y": 4, "z": 7}],
            }
        },
        reverse={},
        confidence=1,
        description="Previous plan",
    )
    approved = ApprovalSet(
        decisions=[ApprovalDecision(op_id=op.op_id, status=ApprovalStatus.APPROVED)]
    )
    doc = ezdxf.new()
    (item,) = RevisionApplier(doc).apply([op], approved).applied
    assert item.success, item.error
    (label,) = doc.modelspace()
    assert label.dxf.insert == (2, 4, 7)
    assert (label.text if kind == "MTEXT" else label.dxf.text) == "Note"
