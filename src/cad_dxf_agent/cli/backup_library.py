"""Publish a verified live SQLite snapshot in the workstation recovery layout."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from ..core.local_document_store import LIBRARY_DATABASE, snapshot_local_library


def _archive(snapshot: Path, output: BinaryIO) -> None:
    snapshot_stat = snapshot.stat()
    snapshot_time = int(snapshot_stat.st_mtime)
    with tarfile.open(fileobj=output, mode="w|gz") as archive:
        directory = tarfile.TarInfo("library")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o700
        directory.mtime = snapshot_time
        archive.addfile(directory)
        database = tarfile.TarInfo(f"library/{LIBRARY_DATABASE}")
        database.mode = 0o600
        database.mtime = snapshot_time
        database.size = snapshot_stat.st_size
        with snapshot.open("rb") as data:
            archive.addfile(database, data)


def run_backup_library(args: argparse.Namespace) -> int:
    directory = args.library_dir or os.environ.get("CAD_LOCAL_LIBRARY_DIR")
    try:
        if not directory:
            raise ValueError("Specify --library-dir or set CAD_LOCAL_LIBRARY_DIR")
        output = None if args.output == "-" else Path(args.output).expanduser()
        if output is None and sys.stdout.isatty():
            raise ValueError("Redirect the binary archive to a file or specify an output path")
        with TemporaryDirectory(dir=output.parent if output else None) as staging:
            snapshot = Path(staging) / LIBRARY_DATABASE
            snapshot_local_library(Path(directory), snapshot)
            if output is None:
                _archive(snapshot, sys.stdout.buffer)
                sys.stdout.buffer.flush()
            else:
                staged = Path(staging) / "archive.tgz"
                with staged.open("xb") as stream:
                    os.chmod(staged, 0o600)
                    _archive(snapshot, stream)
                os.link(staged, output)
                print(f"Saved {output}")
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"cad-analyze: Cannot back up local drawing library: {exc}", file=sys.stderr)
        return 2
    return 0
