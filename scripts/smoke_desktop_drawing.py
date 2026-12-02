"""Exercise the installed Qt Open, Apply and Export routes without a display."""

from __future__ import annotations

import os
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["CAD_LLM_PROVIDER"] = "mock"

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from cad_dxf_agent.core.dxf_reader import load_dxf  # noqa: E402
from cad_dxf_agent.core.renderer import RenderResult  # noqa: E402
from cad_dxf_agent.ui.main_window import MainWindow  # noqa: E402


class InstalledDesktopTest(unittest.TestCase):
    def test_open_apply_export_and_recovery(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.show()
        self.addCleanup(window.close)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(QFileDialog, "getOpenFileName") as choose_open,
            patch.object(QFileDialog, "getSaveFileName") as choose_save,
            patch.object(QMessageBox, "critical") as critical,
            patch.object(QMessageBox, "warning") as warning,
            patch.object(QMessageBox, "information") as info,
        ):
            root = Path(directory)
            source = root / "office plan.dxf"
            original = (
                files("cad_dxf_agent").joinpath("examples", "office", "issued.dxf").read_bytes()
            )
            source.write_bytes(original)
            choose_open.return_value = (str(source), "")
            window.btn_open.click()
            self.assertEqual(window.windowTitle(), "office plan.dxf — CAD DXF Agent")
            self.assertIn("6 entities", window.lbl_file.text())
            initial = window._dxf_path
            self.assertNotEqual(initial, source)
            self.assertEqual(initial.read_bytes(), original)
            # A failed parse or conversion keeps the established drawing fully usable.
            for name in ("broken.dxf", "broken.pdf"):
                invalid = root / name
                invalid.write_bytes(b"invalid drawing")
                choose_open.return_value = (str(invalid), "")
                window.btn_open.click()
                self.assertEqual(window.windowTitle(), "office plan.dxf — CAD DXF Agent")
                self.assertEqual(window._source_path, source)
                self.assertEqual(window._dxf_path, initial)
                self.assertIn("6 entities", window.lbl_file.text())

            alias = root / "linked.dxf"
            os.link(source, alias)
            aliases = [source, alias]
            if os.name != "nt":
                link = root / "symbolic.dxf"
                link.symlink_to(source)
                aliases.append(link)
            for path in aliases:
                critical.reset_mock()
                choose_save.return_value = (str(path), "")
                window._on_export("dxf")
                critical.assert_called_once()
            # Plan with the offline planner, then select a save path as in the UI.
            window.txt_prompt.setPlainText("Move the first line east")
            window.btn_plan.click()
            self.assertIsNotNone(window._worker)
            self.assertTrue(window._worker.wait(30000))
            app.processEvents()
            self.assertTrue(window.btn_apply.isEnabled())
            warning.reset_mock()
            choose_save.return_value = (str(alias), "")
            window.btn_apply.click()
            warning.assert_called_once()
            self.assertIsNone(window._worker)
            edited = root / "approved.dxf"
            choose_save.return_value = (str(edited), "")
            window.btn_apply.click()
            self.assertTrue(window._worker.wait(30000))
            app.processEvents()
            info.assert_called_once()
            self.assertTrue(edited.is_file())
            self.assertNotEqual(load_dxf(edited).entities, load_dxf(source).entities)
            self.assertEqual(source.read_bytes(), original)

            first = edited.read_bytes()
            self.assertEqual(window._dxf_path.read_bytes(), first)
            self.assertEqual(window._context.entities, load_dxf(edited).entities)

            window.btn_plan.click()
            self.assertTrue(window._worker.wait(30000))
            app.processEvents()
            second = root / "second.dxf"
            choose_save.return_value = (str(second), "")
            window.btn_apply.click()
            self.assertTrue(window._worker.wait(30000))
            app.processEvents()
            final = second.read_bytes()
            import ezdxf

            def first_line_x(path):
                return ezdxf.readfile(path).modelspace().query("LINE")[0].dxf.start.x

            displacement = first_line_x(edited) - first_line_x(source)
            self.assertNotEqual(displacement, 0)
            self.assertEqual(first_line_x(second) - first_line_x(edited), displacement)
            for button, expected in [
                (window.btn_undo, first),
                (window.btn_undo, original),
                (window.btn_redo, first),
                (window.btn_redo, final),
            ]:
                self.assertTrue(button.isEnabled())
                button.click()
                self.assertFalse(window.btn_apply.isEnabled())
                export = root / "selected.dxf"
                choose_save.return_value = (str(export), "")
                window._on_export("dxf")
                self.assertEqual(export.read_bytes(), expected)
                self.assertEqual(window._context.entities, load_dxf(export).entities)
            self.assertEqual(edited.read_bytes(), first)
            self.assertEqual(second.read_bytes(), final)
            self.assertEqual(source.read_bytes(), original)

            pdf = root / "office.pdf"
            choose_save.return_value = (str(pdf), "")
            window._on_export("pdf")
            pdf_bytes = pdf.read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF"))

            # A writer that returns a failure after producing bytes cannot replace a delivery.
            def failed_render(dxf, target):
                Path(target).write_bytes(b"partial")
                return RenderResult(Path(target), "pdf", 150, False, "renderer failed")

            with patch("cad_dxf_agent.core.renderer.render_dxf_to_pdf", side_effect=failed_render):
                window._on_export("pdf")
            self.assertEqual(pdf.read_bytes(), pdf_bytes)

            choose_open.return_value = (str(pdf), "")
            window.btn_open.click()
            self.assertEqual(window._source_path, pdf)
            self.assertNotEqual(window._dxf_path, pdf)
            critical.reset_mock()
            choose_save.return_value = (str(pdf), "")
            window._on_export("pdf")
            critical.assert_called_once()
            self.assertEqual(pdf.read_bytes(), pdf_bytes)
            self.assertEqual(alias.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
