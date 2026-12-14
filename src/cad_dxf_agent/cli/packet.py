"""Read named drawing evidence and publish reproducible handoff ZIPs."""

import lzma
import os
import shutil
import zlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo


@contextmanager
def read_packet(path: Path) -> Iterator[ZipFile]:
    try:
        with ZipFile(path) as archive:
            yield archive
    except (BadZipFile, RuntimeError, EOFError, zlib.error, lzma.LZMAError) as exc:
        raise ValueError(f"Cannot read quantity packet: {exc}") from exc


def copy_packet_member(
    archive: ZipFile, name: str, destination: Path, *, max_bytes: int | None = None
) -> None:
    """Copy one unambiguous member to a destination chosen by the reader."""
    if archive.namelist().count(name) != 1:
        raise ValueError(f"Quantity packet must contain exactly one {name}")
    if max_bytes is not None and archive.getinfo(name).file_size > max_bytes:
        raise ValueError(f"Quantity packet member {name} exceeds the {max_bytes}-byte limit")
    with archive.open(name) as source, destination.open("xb") as dest:
        shutil.copyfileobj(source, dest)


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
