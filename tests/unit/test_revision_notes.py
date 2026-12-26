"""Tests for revision note generation."""

from __future__ import annotations

import ezdxf
import pytest

from cad_dxf_agent.core.revision_notes import generate_note_text, insert_revision_note
from cad_dxf_agent.models.cad_schema import Point2D
from cad_dxf_agent.models.config_schema import RevisionNoteConfig
from cad_dxf_agent.models.ops_schema import AppliedChange, EditOperation, OpType


class TestNoteGeneration:
    def test_move_note(self):
        config = RevisionNoteConfig(revision_number=8)
        changes = [
            AppliedChange(
                operation=EditOperation(
                    op_type=OpType.MOVE_ENTITY,
                    target_handle="A1",
                    params={"dx": 24.0, "dy": 0.0},
                ),
                success=True,
                entity_handle="A1",
                description="Moved entity A1",
            )
        ]

        note = generate_note_text(changes, config)
        assert note.startswith("REV 8")
        assert "Moved" in note or "east" in note.lower()

    def test_edit_text_note(self):
        config = RevisionNoteConfig(revision_number=3)
        changes = [
            AppliedChange(
                operation=EditOperation(
                    op_type=OpType.EDIT_TEXT,
                    target_handle="B2",
                    params={"new_text": "Updated Label"},
                ),
                success=True,
                entity_handle="B2",
            )
        ]

        note = generate_note_text(changes, config)
        assert note.startswith("REV 3")
        assert "text" in note.lower() or "Updated" in note

    def test_delete_note(self):
        config = RevisionNoteConfig(revision_number=1)
        changes = [
            AppliedChange(
                operation=EditOperation(
                    op_type=OpType.DELETE_ENTITY,
                    target_handle="C3",
                ),
                success=True,
                entity_handle="C3",
            )
        ]

        note = generate_note_text(changes, config)
        assert note.startswith("REV 1")
        assert "Deleted" in note

    def test_no_changes(self):
        config = RevisionNoteConfig(revision_number=1)
        note = generate_note_text([], config)
        assert "No changes" in note

    def test_failed_changes_only(self):
        config = RevisionNoteConfig(revision_number=1)
        changes = [
            AppliedChange(
                operation=EditOperation(op_type=OpType.MOVE_ENTITY, target_handle="X"),
                success=False,
            )
        ]
        note = generate_note_text(changes, config)
        assert "No successful" in note

    def test_multiple_changes(self):
        config = RevisionNoteConfig(revision_number=5)
        changes = [
            AppliedChange(
                operation=EditOperation(
                    op_type=OpType.MOVE_ENTITY,
                    target_handle="A1",
                    params={"dx": 24.0, "dy": 0.0},
                ),
                success=True,
            ),
            AppliedChange(
                operation=EditOperation(
                    op_type=OpType.DELETE_ENTITY,
                    target_handle="B2",
                ),
                success=True,
            ),
        ]

        note = generate_note_text(changes, config)
        assert note.startswith("REV 5")
        assert ";" in note  # Multiple summaries joined


def test_r12_note_wrap_preserves_encoded_non_latin_labels():
    from ezdxf.lldxf.encoding import encode

    from cad_dxf_agent.core.revision_notes import _r12_note_lines

    note = "REV 2 - " + "変更" * 45
    lines = list(_r12_note_lines(note, "cp1252"))
    assert len(lines) > 1
    assert "".join(lines) == note
    assert all(len(encode(line, "cp1252")) <= 255 for line in lines)


@pytest.mark.parametrize(("version", "kind"), [("R12", "TEXT"), ("R2010", "MTEXT")])
def test_survey_note_anchor_survives_a_second_edit(tmp_path, version, kind):
    drawing = tmp_path / "survey.dxf"
    doc = ezdxf.new(version)
    doc.modelspace().add_line((700000, 4500000), (700100, 4500050))
    doc.saveas(drawing)

    for revision in (1, 2):
        insert_revision_note(drawing, drawing, [], RevisionNoteConfig(revision_number=revision))
    notes = ezdxf.readfile(drawing).modelspace().query(f'{kind}[layer=="AI_REV_NOTES"]')
    assert [note.dxf.insert.vec2 for note in notes] == [(700000, 4499995)] * 2

    explicit = RevisionNoteConfig(anchor_point=Point2D(x=0, y=-50))
    insert_revision_note(drawing, drawing, [], explicit)
    notes = ezdxf.readfile(drawing).modelspace().query(f'{kind}[layer=="AI_REV_NOTES"]')
    assert notes[-1].dxf.insert.vec2 == (0, -50)


@pytest.mark.parametrize("layout_name", ["Model", "Layout1"])
def test_empty_model_and_paper_use_the_legacy_note_anchor(tmp_path, layout_name):
    drawing = tmp_path / "sheet.dxf"
    doc = ezdxf.new()
    if layout_name != "Model":
        doc.layouts.get(layout_name).add_line((1000, 2000), (1100, 2100))
    doc.saveas(drawing)

    insert_revision_note(drawing, drawing, [], RevisionNoteConfig(), layout_name=layout_name)
    target = ezdxf.readfile(drawing).layouts.get(layout_name)
    assert target.query('MTEXT[layer=="AI_REV_NOTES"]').first.dxf.insert.vec2 == (0, -50)
