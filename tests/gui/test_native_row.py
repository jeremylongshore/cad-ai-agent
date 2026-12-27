"""Exercise native plans through the active desktop drawing and independent return."""

import json
from hashlib import sha256
from types import SimpleNamespace

import pytest

from cad_dxf_agent.core.native_row import check_native_row, plan_native_row
from cad_dxf_agent.models.config_schema import RuleConfig
from cad_dxf_agent.models.revision_table import RevisionEntry
from tests.fixtures.revision.title_blocks.build_native import row_example
from tests.gui.test_revision_table import FIXTURE, idle

pytestmark = pytest.mark.gui
BEFORE = FIXTURE.with_name("native-before.dxf")
RETURNED = FIXTURE.with_name("native-return.dxf")
ENTRY = RevisionEntry(revision="C", date="2026-12-26", description="Valve relocated", initials="TH")


def choose(qapp, monkeypatch, dialog, button, path, *, save=False):
    from PySide6.QtWidgets import QFileDialog

    assert button.isVisible() and button.isEnabled()
    chooser = "getSaveFileName" if save else "getOpenFileName"
    monkeypatch.setattr(QFileDialog, chooser, lambda *_: (str(path), ""))
    button.click()
    idle(qapp, dialog)
    qapp.processEvents()


@pytest.fixture
def desktop(qapp, tmp_path, monkeypatch):
    from cad_dxf_agent.ui.main_window import MainWindow
    from cad_dxf_agent.ui.native_row import NativeRowDialog
    from cad_dxf_agent.ui.revision_table import RevisionTableDialog

    window = MainWindow()
    source = tmp_path / "Issued plan.dxf"
    source.write_bytes(BEFORE.read_bytes())
    window.open_drawing(source)
    active = window._dxf_path
    dialogs = []

    def launch(cls, button):
        monkeypatch.setattr(cls, "exec", lambda self: dialogs.append(self))
        monkeypatch.setattr(cls, "deleteLater", lambda self: None)
        button.click()
        dialog = dialogs[-1]
        dialog.show()
        idle(qapp, dialog)
        qapp.processEvents()
        return dialog

    try:
        inventory = launch(RevisionTableDialog, window.btn_revision_table)
        index = next(
            i
            for i, table in enumerate(inventory.inventory.tables, 1)
            if table.kind == "native" and table.target == "34"
        )
        inventory.tables.setCurrentIndex(index)
        assert inventory.native_row.isVisible()
        assert not inventory.issue.isVisible()
        row = launch(NativeRowDialog, inventory.native_row)
        assert row.source == active
        yield SimpleNamespace(row=row, inventory=inventory, active=active)
        assert window._dxf_path == active
    finally:
        for dialog in reversed(dialogs):
            idle(qapp, dialog)
            dialog.close()
        window.close()


def plan(qapp, row):
    for key, edit in row.fields.items():
        edit.setText(getattr(ENTRY, key))
    row.plan.click()
    idle(qapp, row)
    qapp.processEvents()


def test_desktop_plans_and_checks_in_actual_column_order(qapp, desktop, monkeypatch, tmp_path):
    row = desktop.row
    source = desktop.active.read_bytes()
    returned = RETURNED.read_bytes()
    plan(qapp, row)
    assert row.review and not row.check.isEnabled()
    assert row.digest.isReadOnly()
    assert [row.cells.item(i, 0).text() for i in range(4)] == ["R5C1", "R5C2", "R5C3", "R5C4"]
    assert [row.cells.item(i, 1).text() for i in range(4)] == ["REV", "BY", "DATE", "DESCRIPTION"]
    values = ["C", "TH", "2026-12-26", "Valve relocated"]
    for i, value in enumerate(values):
        row.cells.setCurrentCell(i, 2)
        assert row.value.text() == value and row.value.isReadOnly()
    output = tmp_path / "plan.json"
    choose(qapp, monkeypatch, row, row.save_plan, output, save=True)
    raw = output.read_bytes()
    assert sha256(raw).hexdigest() == row.digest.text()
    assert json.loads(raw) == plan_native_row(BEFORE, "A-301", "34", ENTRY).model_dump(mode="json")
    row.confirm.click()
    choose(qapp, monkeypatch, row, row.check, RETURNED)
    assert [row.cells.item(i, 3).text() for i in range(4)] == values
    assert row.returned.text() == sha256(returned).hexdigest()
    receipt = tmp_path / "checked.json"
    choose(qapp, monkeypatch, row, row.save_check, receipt, save=True)
    assert row.result.report == check_native_row(
        BEFORE, RETURNED, raw, row.digest.text(), verify=receipt
    )
    choose(qapp, monkeypatch, row, row.verify, receipt)
    assert row.result.verified and "Saved check verified" in row.status.text()
    # A canceled chooser keeps the prior check, a changed input must discard it.
    choose(qapp, monkeypatch, row, row.check, "")
    assert row.result.verified
    row.confirm.click()
    assert not row.returned.text() and not row.save_check.isEnabled()
    assert not row.verify.isEnabled() and row.result is None
    assert row.cells.item(3, 3).text() == "—"
    row.reset.click()
    assert row.entry.isVisible() and row.review is None
    assert desktop.active.read_bytes() == source and RETURNED.read_bytes() == returned


def test_reopen_exact_bytes_reject_wrong_return_and_recover(qapp, desktop, monkeypatch, tmp_path):
    row = desktop.row
    original = plan_native_row(BEFORE, "A-301", "34", ENTRY)
    raw = (original.model_dump_json(indent=2) + "\n").replace("\n", "\r\n").encode()
    saved = tmp_path / "recipient.json"
    saved.write_bytes(raw.replace(b'"target": "34"', b'"target": "35"'))
    choose(qapp, monkeypatch, row, row.reopen, saved)
    assert row.review is None and "handle" in row.status.text()
    saved.write_bytes(raw)
    choose(qapp, monkeypatch, row, row.reopen, saved)
    assert row.review.raw == raw and not row.save_plan.isVisible()
    assert not row.digest.text()
    row.confirm.click()
    row.digest.setText("0" * 64)
    assert not row.check.isEnabled() and "does not match" in row.status.text()
    row.digest.setText(sha256(raw).hexdigest())
    wrong = tmp_path / "wrong.dxf"
    wrong.write_bytes(RETURNED.read_bytes().replace(b"Pipe clearance", b"Changed history"))
    choose(qapp, monkeypatch, row, row.check, wrong)
    assert "R4C4" in row.status.text() and not row.save_check.isEnabled()
    doc = row_example(True)
    next(e for e in doc.blocks["*T1"].query("MTEXT") if e.text == "TH").dxf.char_height = 0.001
    doc.saveas(wrong)
    choose(qapp, monkeypatch, row, row.check, wrong)
    assert "R5C2 against R4C2" in row.status.text() and not row.save_check.isEnabled()
    choose(qapp, monkeypatch, row, row.check, RETURNED)
    assert row.result.report.plan_sha256 == sha256(raw).hexdigest()
    receipt = tmp_path / "checked.json"
    receipt.write_text(
        row.result.report.model_dump_json().replace("Valve relocated", "Wrong entry")
    )
    choose(qapp, monkeypatch, row, row.verify, receipt)
    assert "differs" in row.status.text() and row.result is None
    choose(qapp, monkeypatch, row, row.check, RETURNED)
    row.digest.clear()
    assert not row.check.isEnabled() and not row.verify.isEnabled() and row.result is None
    assert saved.read_bytes() == raw


def test_do_not_publish_stale_or_overwritten_evidence(qapp, desktop, monkeypatch, tmp_path):
    row = desktop.row
    plan(qapp, row)
    existing = tmp_path / "keep.json"
    existing.write_bytes(b"already reviewed")
    choose(qapp, monkeypatch, row, row.save_plan, existing, save=True)
    assert existing.read_bytes() == b"already reviewed"
    assert "new filename" in row.status.text()
    row.confirm.click()
    other = tmp_path / "returned.dxf"
    other.write_bytes(RETURNED.read_bytes())
    choose(qapp, monkeypatch, row, row.check, other)
    choose(qapp, monkeypatch, row, row.save_check, existing, save=True)
    assert existing.read_bytes() == b"already reviewed"
    assert "new filename" in row.status.text()
    choose(qapp, monkeypatch, row, row.check, other)
    # A different hash, even with a matching table, invalidates the displayed result.
    other.write_bytes(RETURNED.read_bytes() + b"\n")
    output = tmp_path / "stale.json"
    choose(qapp, monkeypatch, row, row.save_check, output, save=True)
    assert not output.exists() and not row.save_check.isEnabled()
    assert "changed" in row.status.text()
    desktop.active.write_bytes(RETURNED.read_bytes())
    choose(qapp, monkeypatch, row, row.save_plan, output, save=True)
    assert not output.exists()
    row.reset.click()
    plan(qapp, row)
    assert row.review is None and row.status.text()


@pytest.mark.parametrize(
    "protection", [{"protected_layers": ["revisions"]}, {"protected_blocks": ["*t1"]}]
)
def test_custom_desktop_protections_apply_to_plan_and_replay(
    qapp, desktop, monkeypatch, tmp_path, protection
):
    row = desktop.row
    row.rules = RuleConfig(**protection)
    plan(qapp, row)
    assert row.review is None and "protected" in row.status.text()
    saved = tmp_path / "foreign.json"
    saved.write_text(plan_native_row(BEFORE, "A-301", "34", ENTRY).model_dump_json())
    choose(qapp, monkeypatch, row, row.reopen, saved)
    assert row.review is None and "protected" in row.status.text()
    assert desktop.active.read_bytes() == BEFORE.read_bytes()
