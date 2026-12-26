"""A fixed set of host-selected inputs, pinned for one local MCP session."""

from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG

from pydantic import BaseModel, ConfigDict

MAX_FILES = 64
MAX_BYTES = 32 * 1024**2
MAX_TOTAL = 128 * 1024**2


class AccessError(ValueError):
    """Only safe, path-free details may cross the transport."""


class Source(BaseModel):
    model_config = ConfigDict(frozen=True)
    source_id: str
    filename: str
    sha256: str
    byte_length: int


def _identity(info: os.stat_result) -> tuple[int, ...]:
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise AccessError("Select a regular file without links.")
    if info.st_size > MAX_BYTES:
        raise AccessError("Source exceeds 32 MiB.")
    # On Windows 3.12 lstat can return creation time in ctime while fstat
    # returns change time. Use the same clock on both sides of the open.
    stamp = info.st_ctime_ns
    if os.name == "nt":
        stamp = getattr(info, "st_birthtime_ns", stamp)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, stamp


@dataclass(frozen=True)
class _File:
    path: Path
    identity: tuple[int, ...]

    def check(self) -> None:
        if (
            self.path.resolve(strict=True) != self.path
            or _identity(self.path.lstat()) != self.identity
        ):
            raise AccessError("Source changed. Restart with the approved inputs.")

    def read(self) -> bytes:
        self.check()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(self.path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if _identity(opened) != self.identity:
                raise AccessError("Source changed during open.")
            data = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (
                len(data) != self.identity[2]
                or _identity(after) != self.identity
                or after.st_ctime_ns != opened.st_ctime_ns
            ):
                raise AccessError("Source changed during read.")
        self.check()
        return data


class Workspace:
    def __init__(self, root: Path, names: list[str]):
        if not 1 <= len(names) <= MAX_FILES:
            raise AccessError("Choose between 1 and 64 files.")
        root = root.resolve(strict=True)
        if not root.is_dir():
            raise AccessError("Choose a workspace directory.")
        self._files: dict[str, _File] = {}
        self.sources: dict[str, Source] = {}
        total = 0
        seen = set()
        for name in names:
            if (
                not name.isprintable()
                or len(name) > 255
                or any(c in name for c in "/\\:")
                or name.startswith(".")
                or Path(name).suffix.lower() not in {".dxf", ".pdf", ".json", ".ifc"}
                or name.casefold() in seen
            ):
                raise AccessError(
                    "Use distinct DXF, PDF, JSON or IFC filenames directly in the workspace."
                )
            seen.add(name.casefold())
            path = root / name
            item = _File(path, _identity(path.lstat()))
            total += item.identity[2]
            if total > MAX_TOTAL:
                raise AccessError("Workspace exceeds 128 MiB.")
            key = secrets.token_hex(16)
            self.sources[key] = Source(
                source_id=key,
                filename=name,
                sha256=hashlib.sha256(item.read()).hexdigest(),
                byte_length=item.identity[2],
            )
            self._files[key] = item

    def validate(self, keys: Iterable[str]) -> list[Source]:
        sources = []
        for key in keys:
            if key not in self._files:
                raise AccessError("Unknown source ID. Use list_sources for this session.")
            self._files[key].check()
            sources.append(self.sources[key])
        return sources

    def recheck(self, sources: list[Source]) -> None:
        for source in sources:
            data = self._files[source.source_id].read()
            if hashlib.sha256(data).hexdigest() != source.sha256:
                raise AccessError("Source changed before save. Restart with the approved inputs.")

    def stage(self, keys: dict[str, str], root: Path) -> dict[str, str]:
        """Map roles to private copies. A caller never supplies a path."""
        paths = {}
        for role, key in keys.items():
            source = self.sources[key]
            data = self._files[key].read()
            if hashlib.sha256(data).hexdigest() != source.sha256:
                raise AccessError("Source bytes changed. Restart with the approved inputs.")
            folder = root / role
            folder.mkdir()
            (folder / source.filename).write_bytes(data)
            paths[role] = str(Path(role) / source.filename)
        return paths
