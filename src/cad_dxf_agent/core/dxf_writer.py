"""DXF file writer — saves modified drawings as new DXF files."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path

import ezdxf
from ezdxf.document import Drawing

from .save_as import check_save_path, staged_save

logger = logging.getLogger(__name__)


def save_dxf_document(
    doc: Drawing, source: Path, output: Path, *, verify: Callable[[Path], None] | None = None
) -> Path:
    """Publish an edited document and keep its filename usable after a failed save."""
    previous_name = doc.filename
    try:
        with staged_save(output, ".dxf", source, overwrite=True) as staged:
            doc.saveas(str(staged))
            if verify is not None:
                verify(staged)
            if output.is_file():
                shutil.copymode(output, staged)
    finally:
        doc.filename = previous_name
    doc.filename = str(output)
    return output


def save_as_new_dxf(
    source_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Save a modified DXF as a new file. Never overwrites the source.

    Returns the output path on success.
    """
    source_path = Path(source_path)
    output_path = Path(output_path)

    check_save_path(output_path, source_path)
    doc = ezdxf.readfile(str(source_path))
    save_dxf_document(doc, source_path, output_path)

    logger.info("Saved modified DXF to: %s", output_path)
    return output_path


def copy_dxf_for_editing(source_path: str | Path, work_path: str | Path) -> Path:
    """Copy source DXF to a working path for in-memory editing.

    Used internally so the original is never touched.
    """
    source_path = Path(source_path)
    work_path = Path(work_path)

    with staged_save(work_path, ".dxf", source_path, overwrite=True) as staged:
        shutil.copy2(source_path, staged)
    return work_path
