"""GUI startup tests — headless MainWindow instantiation."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.mark.gui
class TestMainWindowStartup:
    """Verify MainWindow can be created and has correct initial state."""

    def test_window_creates(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        assert win.windowTitle() == "CAD DXF Agent — Structural Drawing Editor"

    def test_initial_button_states(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        assert win.btn_plan.isEnabled() is False
        assert win.btn_apply.isEnabled() is False
        assert win.btn_undo.isEnabled() is False
        assert win.btn_redo.isEnabled() is False
        assert win.btn_timings.isEnabled() is False

    def test_progress_bar_hidden(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        assert win.progress_bar.isHidden() is True
        assert win.lbl_stage.isHidden() is True

    def test_status_bar_labels(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        assert "Entities: -" in win.lbl_entity_count.text()
        assert "Layers: -" in win.lbl_layer_count.text()

    def test_editable_count_excludes_survey_control(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        win.open_drawing(Path(__file__).parents[1] / "fixtures/revision/locked-survey.dxf")
        assert win.lbl_entity_count.text() == "Entities: 1/2"
        win.close()

    def test_no_worker_on_init(self, qapp):
        from cad_dxf_agent.ui.main_window import MainWindow

        win = MainWindow()
        assert win._worker is None

    @pytest.mark.parametrize("suffix", [".pdf", ".dwg"])
    def test_missing_converter_guidance(self, qapp, tmp_path, monkeypatch, suffix):
        import sys

        from cad_dxf_agent.ui.main_window import MainWindow, QMessageBox

        messages = []
        monkeypatch.setattr(QMessageBox, "warning", lambda _, title, body: messages.append(body))
        monkeypatch.setitem(sys.modules, "cad_dxf_agent.core.converter", None)
        win = MainWindow()
        win.open_drawing(tmp_path / f"drawing{suffix}")
        win.close()
        if suffix == ".pdf":
            assert 'install -r web/backend/requirements-pillow.txt ".[convert]"' in messages[-1]
            assert "python scripts/verify_pillow.py" in messages[-1]
        else:
            assert "ODA File Converter" in messages[-1]
            assert "pillow" not in messages[-1].lower()
