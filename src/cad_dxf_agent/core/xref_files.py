"""Index operator-supplied DXFs. Drawing strings are keys, never filesystem paths."""

from __future__ import annotations

import lzma
import os
import stat
import zlib
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from unicodedata import normalize
from zipfile import BadZipFile, ZipFile, ZipInfo

from ..models.xrefs import Status
from .review import ReviewError, check_files

MAX_FILES = 1024
MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 100 * 1024 * 1024
MAX_ENTRIES = 10000


def _key(value: str) -> str:
    return normalize("NFC", value.replace("\\", "/")).casefold()


@dataclass(frozen=True)
class Lookup:
    status: Status
    path: str | None = None
    remapped: bool = False


def _relative(parent: str, raw: str) -> tuple[Status, str]:
    name = raw.replace("\\", "/")
    if not name or len(name) > 1024 or any(ord(c) < 32 for c in name):
        return "invalid_path", ""
    if name.startswith("/") or PureWindowsPath(name).drive:
        return "absolute_path", ""
    parts = parent.split("/")[:-1]
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return "outside_root", ""
            parts.pop()
        elif ":" in part:
            return "invalid_path", ""
        else:
            parts.append(part)
    path = "/".join(parts)
    if not path.lower().endswith(".dxf"):
        return "unsupported_format", ""
    return "resolved", path


class FileIndex:
    def __init__(self, remaps: tuple[tuple[str, str], ...], archive: ZipFile | None):
        self.archive = archive
        self.entries: dict[str, Path | ZipInfo] = {}
        self.aliases: dict[str, list[str]] = defaultdict(list)
        self.remaps: dict[str, set[str]] = defaultdict(set)
        self.total = 0
        self.set_remaps(remaps)

    def set_remaps(self, remaps: tuple[tuple[str, str], ...]) -> None:
        self.remaps.clear()
        for recorded, destination in remaps:
            self.remaps[_key(recorded)].add(destination)

    def add(self, name: str, entry: Path | ZipInfo) -> None:
        status, path = _relative("", name)
        if status != "resolved" or path != name.replace("\\", "/") or path in self.entries:
            raise ValueError("Duplicate or unsafe DXF member in drawing set.")
        if len(self.entries) >= MAX_FILES:
            raise ReviewError("limit", "Too many DXF files in drawing set.")
        self.entries[path] = entry
        self.aliases[_key(path)].append(path)

    def lookup(self, parent: str, raw: str) -> Lookup:
        remaps = self.remaps.get(_key(raw)) if parent else None
        if remaps and len(remaps) != 1:
            return Lookup("ambiguous", remapped=True)
        status, path = _relative("", next(iter(remaps))) if remaps else _relative(parent, raw)
        if status != "resolved":
            return Lookup(status, remapped=bool(remaps))
        matches = self.aliases.get(_key(path), [])
        if len(matches) != 1:
            return Lookup("ambiguous" if matches else "missing", remapped=bool(remaps))
        return Lookup("resolved", matches[0], bool(remaps))

    def read(self, path: str) -> bytes:
        entry = self.entries[path]
        if isinstance(entry, Path):
            info = entry.lstat()
            if entry.resolve(strict=True) != entry or not stat.S_ISREG(info.st_mode):
                raise ValueError("Source path changed after indexing.")
            size = info.st_size
        else:
            size = entry.file_size
        if size > MAX_FILE or self.total + size > MAX_TOTAL:
            raise ReviewError("limit", "DXF files exceed the drawing set size limit.")
        self.total += size
        if isinstance(entry, Path):
            with entry.open("rb") as source:
                # Validate the open handle before reading, even if the path was swapped.
                opened = os.fstat(source.fileno())
                if not os.path.samestat(opened, info) or entry.resolve(strict=True) != entry:
                    raise ValueError("Source identity changed during open.")
                data = source.read(size + 1)
                if os.fstat(source.fileno()).st_mtime_ns != info.st_mtime_ns:
                    raise ValueError("DXF changed during read.")
        else:
            if self.archive is None:
                raise RuntimeError("Missing drawing set archive")
            with self.archive.open(entry) as member:
                data = member.read(size + 1)
        if len(data) != size:
            raise ValueError("DXF size changed during read.")
        return data


def _raise_walk_error(error: OSError) -> None:
    raise error


@contextmanager
def index_files(
    root: Path | None, archive: Path | None, remaps: tuple[tuple[str, str], ...]
) -> Iterator[FileIndex]:
    if (root is None) == (archive is None):
        raise ValueError("Choose exactly one project root or ZIP.")
    if archive is not None:
        check_files(archive, limit=MAX_TOTAL)
        try:
            with ZipFile(archive) as bundle:
                index = FileIndex(remaps, bundle)
                if len(bundle.filelist) > MAX_ENTRIES:
                    raise ReviewError("limit", "Too many archive entries.")
                for member in bundle.infolist():
                    if member.is_dir() or not member.filename.lower().endswith(".dxf"):
                        continue
                    if stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1:
                        raise ValueError("Use ordinary unencrypted DXFs in the drawing set.")
                    if member.orig_filename != member.filename:
                        raise ValueError("Invalid ZIP member name.")
                    index.add(member.filename, member)
                yield index
        except (BadZipFile, EOFError, zlib.error, lzma.LZMAError, NotImplementedError) as exc:
            raise ValueError("Invalid drawing set ZIP.") from exc
        return
    if root is None or not root.is_dir():
        raise ValueError("Choose a project directory.")
    root = root.resolve(strict=True)
    index = FileIndex(remaps, None)
    count = 0
    for folder, dirs, files in os.walk(root, onerror=_raise_walk_error):
        count += len(dirs) + len(files)
        if count > MAX_ENTRIES:
            raise ReviewError("limit", "Choose a smaller project directory.")
        for filename in files:
            if not filename.lower().endswith(".dxf"):
                continue
            candidate = Path(folder) / filename
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if candidate.resolve(strict=True) == candidate:
                index.add(candidate.relative_to(root).as_posix(), candidate)
    yield index
