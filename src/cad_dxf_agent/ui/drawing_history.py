"""Keep exact saved DXFs available for the desktop editor's undo and redo."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.dxf_reader import load_dxf
from ..core.plan_converter import drawing_digest
from ..models.cad_schema import DrawingContext
from ..models.dimensions import DimensionReceipt


@dataclass
class _Version:
    directory: TemporaryDirectory[str]
    path: Path
    receipt: DimensionReceipt | None


class DrawingHistory:
    def __init__(self, max_edits: int):
        self._max_edits = max_edits
        self._versions: list[_Version] = []
        self._cursor = -1

    @property
    def path(self) -> Path:
        return self._versions[self._cursor].path

    @property
    def can_undo(self) -> bool:
        return self._cursor > 0

    @property
    def can_redo(self) -> bool:
        return self._cursor + 1 < len(self._versions)

    @property
    def receipt(self) -> DimensionReceipt | None:
        return self._versions[self._cursor].receipt

    def record(self, drawing: Path, receipt: DimensionReceipt | None = None) -> DrawingContext:
        directory = TemporaryDirectory(prefix="cad-desktop-")
        target = Path(directory.name) / drawing.name
        try:
            shutil.copyfile(drawing, target)
            if receipt and (
                not self._versions
                or receipt.source_sha256 != drawing_digest(self.path)
                or receipt.output_sha256 != drawing_digest(target)
            ):
                raise ValueError("The saved drawing pair differs from the dimension receipt.")
            projection = (self.path if self._versions else drawing).with_suffix(".prj")
            if projection.is_file():
                shutil.copyfile(projection, target.with_suffix(".prj"))
            context = load_dxf(target)
        except BaseException:
            directory.cleanup()
            raise

        discarded = self._versions[self._cursor + 1 :]
        self._versions[self._cursor + 1 :] = [_Version(directory, target, receipt)]
        if self._max_edits > 0 and len(self._versions) > self._max_edits + 1:
            discarded.append(self._versions.pop(0))
        self._cursor = len(self._versions) - 1
        for version in discarded:
            version.directory.cleanup()
        return context

    def select(self, offset: int) -> DrawingContext:
        index = self._cursor + offset
        if not 0 <= index < len(self._versions):
            raise IndexError("Drawing revision is outside the available history")
        context = load_dxf(self._versions[index].path)
        self._cursor = index
        return context

    def close(self) -> None:
        for version in self._versions:
            version.directory.cleanup()
        self._versions.clear()
        self._cursor = -1
