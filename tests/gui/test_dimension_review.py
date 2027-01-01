"""Replay a desktop selection across native approval, history and receipt export."""

import json
from pathlib import Path
from time import monotonic, sleep

import ezdxf
import pytest

from cad_dxf_agent.core.dimension_delivery import replay_delivery

pytestmark = pytest.mark.gui
FIXTURES = Path(__file__).parents[1] / "fixtures/revision/dimensions"


def idle(qapp, window):
    deadline = monotonic() + 15
    while window._worker is not None:
        qapp.processEvents()
        if monotonic() > deadline:
            pytest.fail("Desktop edit worker did not finish")
        sleep(0.01)


@pytest.fixture
def editor(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from cad_dxf_agent.ui.main_window import MainWindow

    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    window = MainWindow()
    window.show()
    yield window, errors
    idle(qapp, window)
    window.close()
    window.deleteLater()
    qapp.processEvents()
    assert not errors


def review(qapp, window, name, prompt):
    window.open_drawing(FIXTURES / name)
    window.txt_prompt.setPlainText(prompt)
    window.btn_plan.click()
    idle(qapp, window)
    assert window.btn_apply.text() == "Review Selected"
    window.btn_apply.click()
    idle(qapp, window)
    return window.dimension_review.toPlainText()


def test_subset_receipt_tracks_history(editor, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    window, errors = editor
    output = tmp_path / "issued.dxf"
    receipt = tmp_path / "receipt.json"
    targets = iter((output, receipt))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(next(targets)), ""))
    prompt = "rotate 32 by -30 degrees about (0,0) then scale 33 by 1.5 about (90,0)"
    text = review(qapp, window, "angles-mm.dxf", prompt)
    assert "90° → 60°" in text and "R30" in text and "Ø60" in text
    window._op_checkboxes[1].setChecked(False)
    assert window.dimension_review.isHidden() and window.btn_apply.text() == "Review Selected"
    window.btn_apply.click()
    idle(qapp, window)
    text = window.dimension_review.toPlainText()
    assert "90° → 60°" in text and "R30" not in text and "2 affected" in text
    assert not output.exists()
    assert window.btn_apply.text() == "Approve && Apply"
    window.btn_apply.click()
    idle(qapp, window)
    assert not errors
    assert output.read_bytes() == window._dxf_path.read_bytes()
    assert window.btn_receipt.isVisible()
    window.btn_undo.click()
    assert window.btn_receipt.isHidden()
    original = FIXTURES / "angles-mm.dxf"
    assert window._dxf_path.read_bytes() == original.read_bytes()
    assert not window.btn_undo.isEnabled()
    window.btn_redo.click()
    assert window._dxf_path.read_bytes() == output.read_bytes()
    assert window.btn_receipt.isVisible()
    window.btn_receipt.click()
    verified = replay_delivery(original, output, [], json.loads(receipt.read_text()))
    assert verified.drivers == ["32"]
    assert [entry.handle for entry in verified.dimension_updates] == ["35", "4C"]
    assert ezdxf.readfile(output).entitydb["33"].dxf.radius == 20
    window.open_drawing(output)
    assert window.btn_receipt.isHidden()


def test_blocked_graphics_and_stale_source(editor, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    window, errors = editor
    prompt = "scale 31 by 1.5 about (0,0)"
    text = review(qapp, window, "shop.dxf", prompt)
    assert "Saved style would change" in text and "detached" in text
    assert not window.btn_apply.isEnabled()
    text = review(qapp, window, "styled.dxf", prompt)
    assert "120 Millimeters → 180 Millimeters" in text and "FIELD" in text
    assert "may be stale" not in text
    output = tmp_path / "stale.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))
    window._dxf_path.write_bytes((FIXTURES / "shop.dxf").read_bytes())
    window.btn_apply.click()
    idle(qapp, window)
    error = errors.pop()
    assert "drawing changed" in error
    assert not output.exists() and not window.btn_undo.isEnabled()


def test_ordinate_receipt_and_selection(editor, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    window, errors = editor
    output = tmp_path / "hole.dxf"
    receipt = tmp_path / "hole.json"
    targets = iter((output, receipt))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(next(targets)), ""))
    prompt = "move 32 by (15, -5) then move 31 by (5, 2)"
    text = review(qapp, window, "ordinate.dxf", prompt)
    assert "ordinate X 34" in text and "40 Millimeters → 50 Millimeters" in text
    assert "ordinate Y 41" in text and "25 Millimeters → 20 Millimeters" in text
    assert "85 Millimeters → 80 Millimeters" in text and "FIELD" in text
    window._op_checkboxes[1].setChecked(False)
    window.btn_apply.click()
    idle(qapp, window)
    text = window.dimension_review.toPlainText()
    assert "40 Millimeters → 55 Millimeters" in text and "2 affected" in text
    window.btn_apply.click()
    idle(qapp, window)
    assert not errors
    window.btn_receipt.click()
    result = replay_delivery(FIXTURES / "ordinate.dxf", output, [], json.loads(receipt.read_text()))
    assert result.drivers == ["32"]
    assert [u.after for u in result.dimension_updates] == [55, 20]


@pytest.mark.parametrize("sheet", ["plate.dxf", "classic-plate.dxf"])
def test_plate_edge_review_and_save(editor, qapp, monkeypatch, tmp_path, sheet):
    from PySide6.QtWidgets import QFileDialog

    window, errors = editor
    output = tmp_path / "plate-scaled.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))
    text = review(qapp, window, sheet, "scale 31 by 1.25 about (0,0)")
    if sheet == "classic-plate.dxf":
        assert "31 edge 4 end (vertex 33)" in text
    assert "31 edge 4 end" in text and "31 edge 3 start" in text
    assert "40 Millimeters → 20 Millimeters" in text
    window.btn_apply.click()
    idle(qapp, window)
    assert not errors
    result = replay_delivery(FIXTURES / sheet, output, [], None)
    assert [u.after for u in result.dimension_updates] == pytest.approx([100, 20, 125, 110])


def test_desktop_arc_review_shows_limits_and_labels(qapp, editor):
    window, errors = editor
    prompt = "scale 33 by 1.5 about (90,0) then rotate 33 by 45 degrees about (90,0)"
    text = review(qapp, window, "arc-mm.dxf", prompt)
    assert "ARC 33 from 300° to 255°" in text
    assert "R30" in text and "Ø60" in text
    assert not errors
