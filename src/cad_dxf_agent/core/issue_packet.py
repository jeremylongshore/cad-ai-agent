"""Portable revision issues for the desktop and workstation."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from ..models.config_schema import RuleConfig
from ..models.revision_table import IssueReceipt, RowApproval
from .issue_revision import issue_revision
from .plan_converter import drawing_digest
from .review import MAX_SOURCE, ReviewError, check_files, operation
from .save_as import check_save_path


@operation
def issue_packet(
    source: Path,
    saved: bytes,
    approval: RowApproval,
    packet: Path,
    *,
    rules: RuleConfig | None = None,
    run_record: bytes | None = None,
) -> IssueReceipt:
    """Bundle the exact input with a CLI-replayable delivery. Never replace a file."""
    check_files(source, limit=MAX_SOURCE)
    check_save_path(packet, source)
    if packet.is_symlink() or (packet.exists() and not packet.is_file()):
        raise ValueError("Choose a new ZIP filename.")
    with TemporaryDirectory(dir=packet.parent) as directory:
        root = Path(directory)
        snapshot = root / "source.dxf"
        shutil.copyfile(source, snapshot)
        receipt = issue_revision(snapshot, saved, approval, root / "issue", rules=rules)
        staged = root / "delivery.zip"
        with ZipFile(staged, "x") as archive:
            # Fixed member order and timestamps keep retries byte-identical.
            for name in (
                "source.dxf",
                "issue/issued.dxf",
                "issue/preview.json",
                "issue/receipt.json",
            ):
                info = ZipInfo(name)
                info.compress_type = ZIP_DEFLATED
                with (root / name).open("rb") as original, archive.open(info, "w") as member:
                    shutil.copyfileobj(original, member)
            if run_record is not None:
                archive.writestr(ZipInfo("revision-run.json"), run_record)
        if drawing_digest(source) != receipt.source_sha256:
            raise ReviewError("changed", "Drawing changed during approval.")
        try:
            os.link(staged, packet)
        except FileExistsError:
            if (
                packet.is_symlink()
                or not packet.is_file()
                or packet.stat().st_size != staged.stat().st_size
                or drawing_digest(packet) != drawing_digest(staged)
            ):
                raise ValueError("Existing issue ZIP differs. Choose a new filename.") from None
    return receipt
