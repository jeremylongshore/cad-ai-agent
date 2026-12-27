"""Drive the offscreen desktop dialog through review and publication."""

from pathlib import Path
from time import monotonic, sleep
from zipfile import ZipFile

import ezdxf
import pytest

from cad_dxf_agent.core.issue_revision import verify_issue

pytestmark = pytest.mark.gui
FIXTURE = Path(__file__).parents[1] / "fixtures/revision/title_blocks/sheets.dxf"


def idle(qapp, dialog):
    deadline = monotonic() + 30
    while dialog.worker is not None:
        qapp.processEvents()
        if monotonic() > deadline:
            pytest.fail("Desktop revision job did not finish")
        sleep(0.01)


@pytest.mark.parametrize(
    ("target", "layout", "destination"),
    [("5C", "A-102", 3), ("text", "Grid", 2), ("text", "Register", 4), ("43", "Issue sheet", 1)],
)
def test_toolbar_reviews_active_drawing_and_issues_copy(
    qapp, tmp_path, monkeypatch, target, layout, destination
):
    from PySide6.QtWidgets import QFileDialog

    from cad_dxf_agent.ui.main_window import MainWindow
    from cad_dxf_agent.ui.revision_table import RevisionTableDialog

    window = MainWindow()
    assert not window.btn_revision_table.isEnabled()
    source = FIXTURE.with_name("register.dxf") if layout == "Register" else FIXTURE
    if layout == "Issue sheet":
        source = FIXTURE.with_name("frame.dxf")
    window.open_drawing(source)
    active = window._dxf_path
    before = active.read_bytes()
    out = tmp_path / "Issue.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(out), ""))
    # Retain the actual toolbar dialog while driving it from this test.
    dialogs = []
    monkeypatch.setattr(RevisionTableDialog, "exec", lambda self: dialogs.append(self))
    monkeypatch.setattr(RevisionTableDialog, "deleteLater", lambda self: None)
    window.btn_revision_table.click()
    (dialog,) = dialogs
    dialog.show()
    idle(qapp, dialog)
    assert dialog.source == active
    assert not dialog.review.isEnabled()
    index = next(
        i
        for i, t in enumerate(dialog.inventory.tables, 1)
        if t.target == target and t.layout == layout
    )
    dialog.tables.setCurrentIndex(index)
    if layout == "Issue sheet":
        assert "Revision frame" in dialog.status.text()
        assert not dialog.rows.isEnabled() and not dialog.add.isEnabled()
        assert dialog.rows.item(0, 2).text() == "R1C3"
    elif target == "text":
        assert "Grid detected" in dialog.status.text()
        assert dialog.rows.rowCount() == (5 if layout == "Register" else 2)
        assert dialog.rows.item(destination - 1, 0).text() == (
            "A1" if layout == "Register" else "80"
        )
    else:
        assert dialog.rows.item(2, 0).text() == "REV_3"
    code = "D" if layout == "Register" else "B"
    for field, value in zip(
        dialog.fields.values(), (code, "2026-12-25", "Coordination update", "JD"), strict=True
    ):
        field.setText(value)
    dialog.review.click()
    idle(qapp, dialog)
    if target == "5C":
        assert "Duplicate revision B" in dialog.report.toPlainText()
        assert not dialog.issue.isEnabled()
        dialog.fields["revision"].setText("C")
        dialog.review.click()
        idle(qapp, dialog)
    if layout == "Issue sheet":
        assert "Create four TEXT labels" in dialog.report.toPlainText()
    else:
        assert "Issued for review" in dialog.report.toPlainText()
    assert "Proposed row" in dialog.report.toPlainText()
    assert not dialog.issue.isEnabled()
    dialog.reviewer.setText("Seeded operator")
    assert dialog.issue.isEnabled()
    dialog.fields["initials"].setText("TH")
    assert not dialog.issue.isEnabled() and not dialog.report.toPlainText()
    dialog.fields["initials"].setText("JD")
    dialog.review.click()
    idle(qapp, dialog)
    dialog.issue.click()
    dialog.reject()
    assert dialog.isVisible()
    idle(qapp, dialog)
    assert out.exists(), dialog.status.text()
    assert not dialog.issue.isEnabled()
    assert "Blank → Coordination update" in dialog.report.toPlainText()
    with ZipFile(out) as archive:
        assert archive.read("source.dxf") == before == source.read_bytes()
        archive.extractall(tmp_path)
    receipt = verify_issue(tmp_path / "source.dxf", tmp_path / "issue")
    assert receipt.output_sha256 in dialog.report.toPlainText()
    assert receipt.target == target
    assert (receipt.layout, receipt.row) == (layout, destination)
    assert receipt.approval.reviewer == "Seeded operator"
    assert window._dxf_path == active and active.read_bytes() == before
    assert not window.btn_undo.isEnabled()
    dialog.close()
    window.close()


def test_desktop_stale_source_and_native_table_are_read_only(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from cad_dxf_agent.models.config_schema import RuleConfig
    from cad_dxf_agent.ui.revision_table import RevisionTableDialog

    unsupported = RevisionTableDialog(FIXTURE.with_name("unsupported.dxf"), RuleConfig())
    idle(qapp, unsupported)
    for n in range(1, unsupported.tables.count()):
        unsupported.tables.setCurrentIndex(n)
        assert not unsupported.issue.isEnabled() and not unsupported.review.isEnabled()
        assert unsupported.status.text()
    unsupported.close()
    path = tmp_path / "master.partial.ffffffff.dxf"
    path.write_bytes(FIXTURE.read_bytes())
    dialog = RevisionTableDialog(path, RuleConfig())
    idle(qapp, dialog)
    dialog.tables.setCurrentIndex(dialog.tables.findText("A-102 · ISSUE_BOX · 5C"))
    for edit, value in zip(dialog.fields.values(), ("C", "2026-12-25", "Field", "JD"), strict=True):
        edit.setText(value)
    dialog.review.click()
    idle(qapp, dialog)
    dialog.reviewer.setText("JD")
    output = tmp_path / "rejected.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))
    doc = ezdxf.readfile(path)
    doc.modelspace().add_text("Later")
    doc.saveas(path)
    dialog.issue.click()
    idle(qapp, dialog)
    assert "drawing changed" in dialog.status.text()
    assert not output.exists()
    dialog.close()


@pytest.mark.parametrize("sample", ["format", "revised", "linked", "rotated", "nonplot"])
def test_native_grid_is_read_only_and_separate_from_issue_controls(qapp, sample, tmp_path):
    from PySide6.QtWidgets import QAbstractItemView

    from cad_dxf_agent.models.config_schema import RuleConfig
    from cad_dxf_agent.ui.revision_table import RevisionTableDialog

    formatted = sample == "format"
    source = FIXTURE.with_name(f"native-{sample}.dxf")
    if sample == "rotated":
        from tests.unit.test_table_rotation import rotated

        source = tmp_path / "angled.dxf"
        rotated(33).saveas(source)
    if sample == "nonplot":
        source = tmp_path / "nonprint.dxf"
        doc = ezdxf.readfile(FIXTURE.with_name("native-issued.dxf"))
        doc.entitydb["3C"].dxf.layer = "Defpoints"
        doc.saveas(source)
    before = source.read_bytes()
    dialog = RevisionTableDialog(source, RuleConfig())
    dialog.show()
    try:
        idle(qapp, dialog)
        index = next(
            i
            for i, t in enumerate(dialog.inventory.tables, 1)
            if t.kind == "native" and t.target == "34"
        )
        dialog.tables.setCurrentIndex(index)
        grid = dialog.native_grid
        assert grid.isVisible() and not dialog.editor.isVisible()
        assert not dialog.native_row.isVisible()
        assert dialog.graphics.isVisible()
        assert not dialog.issue_hint.isVisible() and not dialog.choose_set.isVisible()
        assert "Layer Revisions · locked" in dialog.graphics.toPlainText()
        assert f"{12 if formatted else 17} cells checked" in dialog.graphics.toPlainText()
        assert grid.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        assert (grid.rowCount(), grid.columnCount()) == (5, 4)
        assert grid.item(0, 1).text() == "[merged]"
        if sample == "rotated":
            assert "Table rotation 33°" in dialog.graphics.toPlainText()
            assert grid.item(2, 2).text() == "Issued for review"
        elif sample == "nonplot":
            assert "Layer Defpoints does not plot (MTEXT 3C)" in dialog.graphics.toPlainText()
            assert grid.item(2, 2).text() == "Issued for review"
        elif formatted:
            assert grid.item(2, 2).text() == (
                "[formatted] ISSUED FOR REVIEW · stored 'Issued for review' · format '%tc1'"
            )
            assert "[conflict] WITHDRAWN" in grid.item(3, 2).text()
            assert "stored '0'" in grid.item(4, 0).text()
            assert "empty flag" in grid.item(4, 1).text()
        elif sample == "linked":
            details = dialog.graphics.toPlainText()
            assert "Linked content 4F · 17 cells checked · 3 differences" in details
            assert "Withdrawn" in details and "Prior route" in details
            assert grid.item(2, 2).text() == "Issued for review"
        else:
            assert grid.item(3, 3).text() == "[blank]"
            assert grid.item(4, 2).text() == "Valve relocated"
        assert not dialog.review.isEnabled() and not dialog.issue.isEnabled()
        dialog.tables.setCurrentIndex(0)
        assert not grid.isVisible() and dialog.editor.isVisible()
        assert dialog.issue_hint.isVisible() and dialog.choose_set.isVisible()
        assert not dialog.graphics.isVisible() and not dialog.graphics.toPlainText()
        assert not dialog.issue.isEnabled()
    finally:
        dialog.close()
    assert source.read_bytes() == before


def test_dwg_rejection_preserves_existing_desktop_export(qapp, monkeypatch, tmp_path):
    from ezdxf.addons import odafc
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from cad_dxf_agent.ui.main_window import MainWindow

    window = MainWindow()
    source = FIXTURE.with_name("native-issued.dxf")
    previous = tmp_path / "Previous issue.dwg"
    previous.write_bytes(b"previous")
    errors = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(previous), ""))
    monkeypatch.setattr(
        QMessageBox, "critical", lambda parent, title, detail: errors.append(detail)
    )
    monkeypatch.setattr(odafc, "is_installed", lambda: True)
    monkeypatch.setattr(odafc, "export_dwg", lambda doc, dest: Path(dest).write_bytes(b"candidate"))
    monkeypatch.setattr(odafc, "readfile", lambda path: ezdxf.readfile(FIXTURE))
    try:
        window.open_drawing(source)
        original = window._dxf_path.read_bytes()
        window._on_export("dwg")
        assert len(errors) == 1 and "native table" in errors[0].lower() and "DXF" in errors[0]
        assert previous.read_bytes() == b"previous"
        monkeypatch.setattr(odafc, "readfile", lambda path: ezdxf.readfile(source))
        window._on_export("dwg")
        assert len(errors) == 1 and previous.read_bytes() == b"candidate"
        assert window._dxf_path.read_bytes() == original
    finally:
        window.close()
