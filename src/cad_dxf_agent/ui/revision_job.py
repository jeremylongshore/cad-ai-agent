"""Keep desktop revision dialogs alive and responsive during native file work."""

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QDialog, QLabel, QWidget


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
        except FileExistsError:
            self.error = "That file already exists. Choose a new filename."
        except Exception as exc:
            self.error = str(exc) or "Could not complete the revision review."


class RevisionDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: _Job | None = None
        self.controls = QWidget(self)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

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
            self._failed()
        else:
            self._succeeded(job.result)

    def _failed(self):
        """The status label already contains the operation error."""

    def _succeeded(self, result):
        raise NotImplementedError
