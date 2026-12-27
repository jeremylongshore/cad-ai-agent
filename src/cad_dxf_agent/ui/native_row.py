"""Plan a native row for a CAD operator and check their separate return."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.native_row import check_native_row, plan_native_row, replay_native_plan
from ..core.pdf_measure import parse_evidence_json
from ..core.review import check_files
from ..core.sheet_manifest import save_sidecar
from ..models.config_schema import RuleConfig
from ..models.revision_table import (
    FIELDS,
    NativeRowCheck,
    NativeRowPlan,
    NativeTableWithGraphics,
    RevisionEntry,
)
from .revision_job import RevisionDialog


@dataclass(frozen=True)
class _Review:
    plan: NativeRowPlan
    raw: bytes
    reopened: bool

    @property
    def digest(self):
        return sha256(self.raw).hexdigest()


@dataclass(frozen=True)
class _Return:
    path: Path
    report: NativeRowCheck
    verified: bool


def _line():
    line = QLineEdit()
    line.setReadOnly(True)
    return line


class NativeRowDialog(RevisionDialog):
    def __init__(
        self, source: Path, table: NativeTableWithGraphics, rules: RuleConfig, parent=None
    ):
        super().__init__(parent)
        self.source, self.table, self.rules = source, table, rules
        self.review: _Review | None = None
        self.result: _Return | None = None
        self.setWindowTitle(f"Native revision row — {source.name}")
        self.resize(720, 480)
        layout = QVBoxLayout(self)
        heading = QLabel()
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setText(f"{table.layout}  ·  Table {table.target}  ·  {source.name}")
        heading.setWordWrap(True)
        font = heading.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() + 2)
        heading.setFont(font)
        layout.addWidget(heading)
        layout.addWidget(
            QLabel("Enter the row in a separate copy in CAD. Both drawings stay unchanged here.")
        )
        layout.addWidget(self.controls, 1)
        body = QVBoxLayout(self.controls)
        body.setContentsMargins(0, 0, 0, 0)
        source_hash = _line()
        source_hash.setText(table.source_sha256)
        source_hash.setCursorPosition(0)
        origin = QFormLayout()
        origin.addRow("Original SHA-256", source_hash)
        body.addLayout(origin)

        self.entry = QWidget()
        body.addWidget(self.entry)
        form = QFormLayout(self.entry)
        form.setContentsMargins(0, 0, 0, 0)
        history = QPlainTextEdit()
        history.setReadOnly(True)
        history.setAccessibleName("Original revision table")
        history.setPlainText(
            "\n".join(
                f"R{number}    " + "  ·  ".join(cell.label for cell in row if cell.kind != "merged")
                for number, row in enumerate(table.rows, 1)
            )
        )
        form.addRow("Original rows", history)
        self.fields = {}
        for key, label in zip(
            FIELDS, ("Revision", "Issue date", "Description", "Initials"), strict=True
        ):
            edit = QLineEdit()
            edit.setMaxLength(255)
            form.addRow(label, edit)
            self.fields[key] = edit
        self.fields["date"].setPlaceholderText("YYYY-MM-DD")
        self.plan = QPushButton("Plan next row")
        self.plan.clicked.connect(self._plan)
        self.reopen = QPushButton("Reopen saved plan…")
        self.reopen.clicked.connect(self._reopen)
        form.addRow(self.reopen, self.plan)

        self.comparison = QWidget()
        body.addWidget(self.comparison)
        panel = QVBoxLayout(self.comparison)
        panel.setContentsMargins(0, 0, 0, 0)
        self.cells = QTableWidget(4, 4)
        self.cells.setAccessibleName("Planned and returned revision cells")
        self.cells.setHorizontalHeaderLabels(["Cell", "Heading", "Planned", "Returned"])
        self.cells.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cells.setAlternatingRowColors(True)
        self.cells.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.cells.verticalHeader().hide()
        header = self.cells.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in (0, 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.sectionResized.connect(self.cells.resizeRowsToContents)
        panel.addWidget(self.cells)
        self.value = _line()
        self.value.setPlaceholderText("Select a row above to copy its planned value")
        self.value.setAccessibleName("Selected planned value")
        self.cells.currentCellChanged.connect(self._select_cell)
        panel.addWidget(self.value)
        self.digest = QLineEdit()
        self.digest.setMaxLength(128)
        self.digest.setPlaceholderText("Paste the SHA-256 recorded when you reviewed the plan")
        self.digest.textChanged.connect(self._invalidate)
        self.confirm = QCheckBox("I reviewed the four values and their positions.")
        self.confirm.toggled.connect(self._invalidate)
        self.returned = _line()
        self.returned.setPlaceholderText("Choose the DXF returned from CAD")
        details = QFormLayout()
        details.addRow("Plan SHA-256", self.digest)
        details.addRow(self.confirm)
        details.addRow("Return SHA-256", self.returned)
        panel.addLayout(details)
        self.save_plan = QPushButton("Save row plan…")
        self.save_plan.clicked.connect(self._save_plan)
        self.check = QPushButton("Check returned DXF…")
        self.check.clicked.connect(self._check)
        self.save_check = QPushButton("Save row check…")
        self.save_check.clicked.connect(self._save_check)
        self.verify = QPushButton("Verify saved check…")
        self.verify.clicked.connect(self._verify)
        self.reset = QPushButton("Start over")
        self.reset.setAutoDefault(False)
        self.reset.clicked.connect(self._reset)
        actions = QHBoxLayout()
        actions.addWidget(self.reset)
        actions.addStretch()
        for button in (self.save_plan, self.check, self.save_check, self.verify):
            button.setAutoDefault(False)
            actions.addWidget(button)
        panel.addLayout(actions)
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        footer.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)
        self._reset()

    def _select_cell(self, row):
        item = self.cells.item(row, 2) if row >= 0 else None
        self.value.setText(item.text() if item else "")
        self.value.setCursorPosition(0)
        self.value.selectAll()

    def _reset(self):
        self.review = self.result = None
        self.comparison.hide()
        self.reset.hide()
        self.entry.show()
        self.digest.clear()
        self.cells.setCurrentCell(-1, -1)
        self.cells.clearContents()
        self.value.clear()
        self.confirm.setChecked(False)
        self._invalidate()
        self.fields["revision"].setFocus()

    def _invalidate(self):
        self.result = None
        self.returned.clear()
        self.status.clear()
        self.save_check.setEnabled(False)
        self.verify.setEnabled(False)
        for row in range(4):
            self.cells.setItem(row, 3, QTableWidgetItem("—"))
        digest = self.digest.text().strip()
        matches = self.review is not None and digest == self.review.digest
        self.check.setEnabled(matches and self.confirm.isChecked())
        if digest and not matches:
            self.status.setText("The recorded SHA-256 does not match the opened plan.")

    def _plan(self):
        try:
            entry = RevisionEntry.model_validate({k: e.text() for k, e in self.fields.items()})
        except ValidationError as exc:
            error = exc.errors(include_input=False)[0]
            self.status.setText(f"{error['loc'][0]} · {error['msg']}")
            return
        self._start("Reading the next empty row…", lambda: self._prepare(entry=entry))

    def _reopen(self):
        name, _ = QFileDialog.getOpenFileName(self, "Reopen row plan", "", "Row plan (*.json)")
        if name:
            self._start("Replaying the plan…", lambda: self._prepare(path=Path(name)))

    def _prepare(self, *, entry=None, path=None):
        if path:
            check_files(path)
            raw = path.read_bytes()
            plan = replay_native_plan(
                self.source, parse_evidence_json(raw, "row plan"), rules=self.rules
            )
        else:
            plan = plan_native_row(
                self.source, self.table.layout, self.table.target, entry, rules=self.rules
            )
            raw = (plan.model_dump_json(indent=2) + "\n").encode()
        if plan.original != self.table:
            raise ValueError("Drawing or table changed. Reopen the original revision table.")
        return _Review(plan, raw, path is not None)

    def _save_plan(self):
        assert self.review
        review = self.review
        name, _ = QFileDialog.getSaveFileName(
            self, "Save row plan", "native-plan.json", "JSON (*.json)"
        )
        if not name:
            return

        def write():
            current = replay_native_plan(
                self.source, parse_evidence_json(review.raw, "row plan"), rules=self.rules
            )
            save_sidecar(current, Path(name))
            return Path(name)

        self._start("Checking the original and saving the plan…", write)

    def _check(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose returned drawing", "", "DXF (*.dxf)")
        if name:
            self._compare(Path(name))

    def _verify(self):
        assert self.result
        name, _ = QFileDialog.getOpenFileName(self, "Verify row check", "", "Row check (*.json)")
        if name:
            self._compare(self.result.path, verify=Path(name))

    def _save_check(self):
        assert self.result
        name, _ = QFileDialog.getSaveFileName(
            self, "Save row check", "native-check.json", "JSON (*.json)"
        )
        if name:
            self._compare(self.result.path, output=Path(name))

    def _compare(self, path, *, verify=None, output=None):
        assert self.review
        review = self.review
        previous = self.result
        approved = self.digest.text().strip()
        self._invalidate()

        def check():
            report = check_native_row(
                self.source, path, review.raw, approved, verify=verify, rules=self.rules
            )
            if previous and (verify or output) and previous.report != report:
                raise ValueError("The returned drawing changed. Check it again before continuing.")
            if output:
                save_sidecar(report, output)
            return _Return(path, report, verify is not None), output

        self._start("Checking the original, plan and returned drawing…", check)

    def _failed(self):
        # A failed recheck must never leave an earlier success visible.
        error = self.status.text()
        self._invalidate()
        self.status.setText(error)

    def _succeeded(self, result):
        if isinstance(result, _Review):
            self.review = result
            self.entry.hide()
            self.comparison.show()
            self.reset.show()
            self.digest.setReadOnly(not result.reopened)
            self.save_plan.setVisible(not result.reopened)
            if not result.reopened:
                self.digest.setText(result.digest)
                self.digest.setCursorPosition(0)
            self._invalidate()
            plan = result.plan
            headers = self.table.rows[plan.header_row - 1]
            for row, field in enumerate(plan.columns):
                for column, text in enumerate(
                    (
                        f"R{plan.destination}C{row + 1}",
                        headers[row].value,
                        getattr(plan.entry, field),
                    )
                ):
                    self.cells.setItem(row, column, QTableWidgetItem(text))
            self.cells.resizeRowsToContents()
            self.status.setText(
                "Enter the recorded digest."
                if result.reopened
                else "Save the plan and record its SHA-256 separately."
            )
            return
        if isinstance(result, Path):
            self.status.setText(f"Saved {result}")
            return
        self.result, output = result
        checked = self.result.report
        for row, cell in enumerate(checked.returned.rows[checked.plan.destination - 1]):
            self.cells.setItem(row, 3, QTableWidgetItem(cell.value))
        self.cells.resizeRowsToContents()
        self.returned.setText(checked.returned.source_sha256)
        self.returned.setCursorPosition(0)
        self.save_check.setEnabled(True)
        self.verify.setEnabled(True)
        message = "Saved check verified" if self.result.verified else "Four values match"
        self.status.setText(
            f"{message} · {self.result.path.name}. Check the full sheet and plot in CAD."
            + (f"\nSaved {output}" if output else "")
        )
