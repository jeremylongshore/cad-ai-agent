"""Publish a reproducible ZIP of drawing evidence without overwriting a delivery."""

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def publish_packet(output: Path, members: Mapping[str, Path | bytes]) -> None:
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "packet.zip"
        with ZipFile(staged, "x") as archive:
            for name, source in sorted(members.items()):
                # ZipInfo defaults to the ZIP epoch. Ignore staging times and host permissions.
                entry = ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                entry.compress_type = ZIP_DEFLATED
                if isinstance(source, Path):
                    entry.file_size = source.stat().st_size
                    with source.open("rb") as reader, archive.open(entry, "w") as writer:
                        shutil.copyfileobj(reader, writer)
                else:
                    archive.writestr(entry, source)
        os.link(staged, output)
