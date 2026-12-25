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

from ..core.packet_manifest import MANIFEST, PacketKind, manifest_bytes, verify_manifest


@contextmanager
def read_packet(
    path: Path,
    kind: PacketKind,
    *,
    require_manifest: bool = False,
    max_member_bytes: int | None = None,
) -> Iterator[ZipFile]:
    try:
        with ZipFile(path) as archive:
            verify_manifest(
                archive, kind, required=require_manifest, max_member_bytes=max_member_bytes
            )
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


def publish_packet(
    output: Path,
    members: Mapping[str, Path | bytes],
    *,
    manifest: PacketKind | None = None,
    directories: bool = False,
) -> None:
    if manifest is not None and MANIFEST in members:
        raise ValueError("The packet writer supplies manifest.json")
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "packet.zip"
        with ZipFile(staged, "x") as archive:
            if directories:
                for folder in sorted({name.split("/")[0] for name in members if "/" in name}):
                    entry = ZipInfo(folder + "/")
                    entry.create_system = 3
                    entry.external_attr = (0o40755 << 16) | 0x10
                    archive.writestr(entry, b"")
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
            if manifest is not None:
                entry = ZipInfo(MANIFEST)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, manifest_bytes(archive, manifest))
        os.link(staged, output)
