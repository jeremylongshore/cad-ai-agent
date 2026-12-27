"""Review native sheet fields against the desktop's active history snapshot."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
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

from ..core.issue_packet import issue_packet
from ..core.revision_table import review_table
from ..models.config_schema import RuleConfig
from ..models.revision_table import (
    FIELDS,
    Inventory,
    IssueReceipt,
    Preview,
    RowApproval,
    Selection,
    SetPreview,
)

_LABELS = ("Revision", "Issue date", "Description", "Initials")


class _Job(QThread):
    """Run DXF parsing and export off the Qt event loop."""

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.task()
        except Exception as exc:
            self.error = str(exc) or "Could not complete the revision review."


class RevisionTableDialog(QDialog):
    def __init__(self, path: Path, rules: RuleConfig, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Revision table — {path.name}")
        self.resize(720, 690)
        self.source = path
        self.rules = rules
        self.worker: _Job | None = None
        self.inventory: Inventory | None = None
        self.preview: Preview | None = None
        self.output: Path | None = None
        self.drawing_set: Path | None = None
        layout = QVBoxLayout(self)
        if ".partial." in path.name.lower():
            layout.addWidget(
                QLabel("Partial drawing. Issuing a row leaves failed edits unapplied.")
            )
        self.issue_hint = QLabel(
            "Issue one row in a separate copy. The open drawing stays unchanged."
        )
        layout.addWidget(self.issue_hint)
        self.controls = QWidget()
        layout.addWidget(self.controls)
        form = QFormLayout(self.controls)
        form.setContentsMargins(0, 0, 0, 0)
        self.tables = QComboBox()
        form.addRow("Sheet and source", self.tables)
        self.choose_set = QPushButton("Choose verified ZIP…")
        self.choose_set.clicked.connect(self._choose_set)
        self.set_label = QLabel("Drawing set")
        form.addRow(self.set_label, self.choose_set)
        self.native_grid = QTableWidget()
        self.native_grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.native_grid.setMinimumHeight(280)
        self.native_grid.hide()
        form.addRow(self.native_grid)
        self.graphics = QPlainTextEdit()
        self.graphics.setReadOnly(True)
        self.graphics.setAccessibleName("Native table graphics")
        self.graphics.setMaximumHeight(120)
        self.graphics.hide()
        form.addRow(self.graphics)
        self.editor = QWidget()
        form.addRow(self.editor)
        form = QFormLayout(self.editor)
        form.setContentsMargins(0, 0, 0, 0)
        self.available = QPlainTextEdit()
        self.available.setReadOnly(True)
        self.available.setMaximumHeight(100)
        form.addRow("Available cells", self.available)
        self.rows = QTableWidget(0, 4)
        self.rows.setHorizontalHeaderLabels(_LABELS)
        self.rows.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows.setMaximumHeight(140)
        form.addRow("Rows in issue order", self.rows)
        actions = QHBoxLayout()
        self.add = QPushButton("Add row")
        self.remove = QPushButton("Remove last row")
        actions.addWidget(self.add)
        actions.addWidget(self.remove)
        form.addRow(actions)
        self.fields = {}
        for field, label in zip(FIELDS, _LABELS, strict=True):
            edit = QLineEdit()
            edit.setMaxLength(255)
            edit.textChanged.connect(self._invalidate)
            self.fields[field] = edit
            form.addRow(label, edit)
        self.fields["date"].setPlaceholderText("YYYY-MM-DD")
        self.review = QPushButton("Preview row")
        self.review.clicked.connect(self._review)
        form.addRow(self.review)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setMinimumHeight(105)
        form.addRow("Row review", self.report)
        self.reviewer = QLineEdit()
        self.reviewer.setMaxLength(255)
        form.addRow("Reviewer name", self.reviewer)
        self.issue = QPushButton("Approve and issue ZIP…")
        self.issue.setAutoDefault(False)
        self.issue.setEnabled(False)
        self.issue.clicked.connect(self._issue)
        form.addRow(self.issue)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.tables.currentIndexChanged.connect(self._select)
        self.rows.itemChanged.connect(self._invalidate)
        self.add.clicked.connect(self._add_row)
        self.remove.clicked.connect(self._remove_row)
        self.reviewer.textChanged.connect(self._enable_issue)
        self._start("Reading layouts…", lambda: review_table(path))

    def reject(self):
        if not self.worker:
            super().reject()

    def _start(self, message, task):
        self.controls.setEnabled(False)
        self.status.setText(message)
        self.worker = _Job(task, self)
        self.worker.finished.connect(self._finish)
        self.worker.start()

    def _finish(self):
        job = self.worker
        assert job is not None
        job.wait()
        job.task = None
        self.worker = None
        job.deleteLater()
        self.controls.setEnabled(True)
        self.status.setText(job.error)
        if job.error:
            if not self.inventory:
                self.controls.setEnabled(False)
            return
        result = job.result
        if isinstance(result, Inventory):
            self.inventory = result
            self.tables.addItem("Choose a sheet and source")
            for table in result.tables:
                self.tables.addItem(
                    f"{table.layout} · {table.block or table.kind} · {table.target}"
                )
            if not result.tables:
                self.status.setText("No revision sources on this drawing.")
        elif isinstance(result, Preview):
            lines = [
                f"Row {i}: " + " | ".join(f"{c.handle or c.key} {c.text or 'Blank'}" for c in row)
                for i, row in enumerate(result.current, 1)
            ]
            if isinstance(result, SetPreview):
                binding = result.drawing_set
                lines.insert(
                    0,
                    f"{binding.host} · {len(binding.drawings)} drawings · "
                    f"{binding.resolved} resolved · "
                    f"{binding.excluded_overlays} nested overlays excluded",
                )
            if result.destination:
                self.preview = result
                if result.kind == "framed":
                    cells = result.current[result.destination - 1]
                    lines.append(
                        f"Create four TEXT labels on {cells[0].layer} at "
                        + ", ".join(f"({c.position[0]:g}, {c.position[1]:g})" for c in cells)
                    )
                entry = result.selection.entry
                lines.append(
                    f"Proposed row {result.destination}: "
                    + " | ".join(getattr(entry, key) for key in FIELDS)
                )
            self.report.setPlainText("\n".join(lines + result.problems))
            self._enable_issue()
        elif isinstance(result, IssueReceipt):
            self.report.setPlainText(
                "\n".join(
                    [
                        f"Issued {result.layout} · Row {result.row} · {result.approval.reviewer}",
                        *(
                            f"{c.handle} {c.tag}: {c.before or 'Blank'} → {c.after}"
                            for c in result.changes
                        ),
                        f"DXF SHA-256 {result.output_sha256}",
                    ]
                )
            )
            self.status.setText(f"Saved {self.output}")
            self.preview = None
            self._enable_issue()

    def _enable_issue(self):
        self.issue.setEnabled(bool(self.preview and self.reviewer.text().strip()))

    def _invalidate(self):
        self.preview = None
        self.issue.setEnabled(False)
        self.status.clear()
        self.report.clear()

    def _add_row(self):
        self._resize(1)

    def _remove_row(self):
        self._resize(-1)

    def _resize(self, delta):
        self.rows.setRowCount(self.rows.rowCount() + delta)
        self.add.setEnabled(self.rows.rowCount() < 100)
        self.remove.setEnabled(self.rows.rowCount() > 1)
        self._invalidate()

    def _select(self, index):
        self._invalidate()
        self.reviewer.clear()
        self.rows.setRowCount(0)
        self.available.clear()
        assert self.inventory
        table = self.inventory.tables[index - 1] if index > 0 else None
        enabled = bool(table and not table.problems)
        for control in (self.review, self.rows, self.add, self.remove):
            control.setEnabled(enabled)
        native = table.native if table else None
        for control in (self.issue_hint, self.choose_set, self.set_label):
            control.setVisible(not table or table.kind != "native")
        self.editor.setVisible(native is None)
        self.native_grid.setVisible(native is not None)
        self.graphics.setVisible(native is not None)
        self.graphics.clear()
        if native:
            self.graphics.setPlainText("\n".join(native.graphics.lines()))
            height, width = native.shape
            grid = self.native_grid
            grid.clear()
            grid.setColumnCount(width)
            grid.setRowCount(height)
            for i, row in enumerate(native.rows):
                for j, cell in enumerate(row):
                    item = QTableWidgetItem(cell.label)
                    item.setToolTip(f"R{i + 1}C{j + 1} · {cell.kind}")
                    grid.setItem(i, j, item)
            grid.resizeColumnsToContents()
            self.status.setText(
                f"Read-only · {height} rows × {width} columns · {native.graphics_block}\n"
                "Check external links and plotted appearance in CAD."
            )
            return
        if table is None:
            return
        self.available.setPlainText(
            "\n".join(
                f"{c.key}  ·  {c.entity} {c.handle}  ·  {c.text or 'Blank'}  ·  {c.layer}  "
                f"({c.position[0]:g}, {c.position[1]:g})  {' '.join(c.problems)}"
                for c in table.cells
            )
        )
        if table.problems:
            self.status.setText(" ".join(table.problems))
            return
        self._resize(len(table.suggested_rows) or (2 if table.kind == "text" else 1))
        for i, row in enumerate(table.suggested_rows):
            for j, value in enumerate(row):
                self.rows.setItem(i, j, QTableWidgetItem(value))
        if table.kind == "framed":
            for control in (self.rows, self.add, self.remove):
                control.setEnabled(False)
            self.status.setText(
                "Revision frame detected. Approval creates four text labels in the first empty row."
            )
        elif table.kind == "text":
            if table.suggested_rows:
                self.status.setText(
                    "Grid detected. Check the handles and issue order before previewing."
                )
            else:
                self.status.setText("Enter all text handles in row order, including the blank row.")

    def _choose_set(self):
        if self.drawing_set:
            self.drawing_set = None
            self.choose_set.setText("Choose verified ZIP…")
        else:
            name, _ = QFileDialog.getOpenFileName(
                self, "Set containing this host", "", "Verified drawing ZIP (*.zip)"
            )
            if not name:
                return
            self.drawing_set = Path(name)
            self.choose_set.setText(f"Remove {self.drawing_set.name}")
        self._invalidate()

    def _review(self):
        self._invalidate()
        assert self.inventory
        table = self.inventory.tables[self.tables.currentIndex() - 1]
        rows = [
            [item.text() if (item := self.rows.item(i, j)) else "" for j in range(4)]
            for i in range(self.rows.rowCount())
        ]
        try:
            selection = Selection.model_validate(
                {
                    "layout": table.layout,
                    "target": table.target,
                    "rows": rows,
                    "entry": {k: edit.text() for k, edit in self.fields.items()},
                }
            )
        except ValidationError as exc:
            first = exc.errors(include_input=False)[0]
            self.status.setText(f"{'.'.join(map(str, first['loc']))} · {first['msg']}")
            return
        digest = self.inventory.source_sha256
        self._start(
            "Checking row…",
            lambda: review_table(self.source, selection, digest, drawing_set=self.drawing_set),
        )

    def _issue(self):
        if self.preview is None:
            return
        saved = self.preview.model_dump_json(indent=2).encode()
        try:
            approval = RowApproval(
                reviewer=self.reviewer.text(), preview_sha256=hashlib.sha256(saved).hexdigest()
            )
        except ValidationError:
            self.status.setText("Enter a reviewer name on one line.")
            return
        name, _ = QFileDialog.getSaveFileName(
            self, "Save approved issue", self.source.stem + "-issue.zip", "Revision ZIP (*.zip)"
        )
        if not name:
            return
        path = Path(name)
        self.output = path
        self._start(
            "Verifying issued copy…",
            lambda: issue_packet(
                self.source, saved, approval, path, rules=self.rules, drawing_set=self.drawing_set
            ),
        )
