"""SQLite document library for the single-user local browser."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..models.document_schema import UserDocument
from ..models.work_progress_schema import WorkProgress
from .document_store import DocumentStore

LIBRARY_DATABASE = "library.sqlite3"


def snapshot_local_library(directory: Path, destination: Path) -> None:
    """Copy a live library to a new standalone SQLite file inside a private staging directory."""
    source = directory.expanduser().resolve() / LIBRARY_DATABASE
    if not source.is_file():
        raise ValueError(f"No local drawing library at {source}. Open Documents to initialize it.")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live:
        with destination.open("xb"):
            pass
        with closing(sqlite3.connect(destination)) as snapshot:
            live.backup(snapshot, pages=256)
            # Ship one self-contained file even when the live library uses a WAL.
            snapshot.execute("PRAGMA journal_mode=DELETE")
            if snapshot.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("The library snapshot failed SQLite integrity verification")
            snapshot.execute(
                "SELECT user_id, doc_id, info, last_accessed, original, progress, working "
                "FROM documents LIMIT 0"
            )


class LocalDocumentStore(DocumentStore):
    """Keep originals and working revisions together. A NULL original marks a deleted row."""

    def __init__(self, directory: Path) -> None:
        directory = directory.expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = directory / LIBRARY_DATABASE
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with self._connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS documents (
                    user_id TEXT NOT NULL, doc_id TEXT NOT NULL, info TEXT NOT NULL,
                    last_accessed TEXT NOT NULL, original BLOB, progress TEXT, working BLOB,
                    PRIMARY KEY (user_id, doc_id)
                )
            """)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    @staticmethod
    def _document(row: sqlite3.Row) -> UserDocument:
        doc = UserDocument.model_validate_json(row["info"])
        doc.last_accessed = row["last_accessed"]
        doc.has_work_progress = bool(row["has_progress"])
        return doc

    def _list_documents(self, db: sqlite3.Connection, user_id: str) -> list[UserDocument]:
        rows = db.execute(
            """
            SELECT info, last_accessed, progress IS NOT NULL AS has_progress FROM documents
            WHERE user_id=? AND original IS NOT NULL ORDER BY last_accessed DESC, doc_id
            """,
            (user_id,),
        )
        return [self._document(row) for row in rows]

    def list_documents(self, user_id: str) -> list[UserDocument]:
        with self._connection() as db:
            return self._list_documents(db, user_id)

    def save_document(
        self, user_id: str, filename: str, data: bytes, metadata: dict[str, Any] | None = None
    ) -> UserDocument:
        doc = UserDocument(
            user_id=user_id, filename=filename, file_size_bytes=len(data), metadata=metadata or {}
        )
        with self._connection() as db:
            # Reserve the writer before counting so concurrent uploads share the same quota.
            db.execute("BEGIN IMMEDIATE")
            self._check_limits(user_id, len(data), self._list_documents(db, user_id))
            db.execute(
                """
                INSERT INTO documents(user_id, doc_id, info, last_accessed, original)
                VALUES(?, ?, ?, ?, ?)
                """,
                (user_id, doc.doc_id, doc.model_dump_json(), doc.last_accessed, data),
            )
        return doc

    def get_document(self, user_id: str, doc_id: str) -> UserDocument | None:
        with self._connection() as db:
            row = db.execute(
                """
                SELECT info, last_accessed, progress IS NOT NULL AS has_progress FROM documents
                WHERE user_id=? AND doc_id=? AND original IS NOT NULL
                """,
                (user_id, doc_id),
            ).fetchone()
            return self._document(row) if row else None

    def get_file_data(self, user_id: str, doc_id: str) -> bytes | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT original FROM documents WHERE user_id=? AND doc_id=?", (user_id, doc_id)
            ).fetchone()
            return row[0] if row else None

    def touch_document(self, user_id: str, doc_id: str) -> bool:
        with self._connection() as db:
            cursor = db.execute(
                """
                UPDATE documents SET last_accessed=?
                WHERE user_id=? AND doc_id=? AND original IS NOT NULL
                """,
                (datetime.now(UTC).isoformat(), user_id, doc_id),
            )
            return cursor.rowcount == 1

    def delete_document(self, user_id: str, doc_id: str) -> bool:
        with self._connection() as db:
            cursor = db.execute(
                """
                UPDATE documents SET original=NULL, progress=NULL, working=NULL
                WHERE user_id=? AND doc_id=? AND original IS NOT NULL
                """,
                (user_id, doc_id),
            )
            return cursor.rowcount == 1

    def save_work_progress(
        self,
        user_id: str,
        doc_id: str,
        progress: WorkProgress,
        working_dxf_path: Path | None = None,
    ) -> None:
        if (progress.user_id, progress.doc_id) != (user_id, doc_id):
            raise ValueError("Work progress belongs to another document.")
        if progress.has_working_dxf != (working_dxf_path is not None):
            raise ValueError("Work progress and the edited drawing must be saved together.")
        working = working_dxf_path.read_bytes() if working_dxf_path is not None else None
        if working == b"":
            raise ValueError("The edited drawing is empty.")
        with self._connection() as db:
            count = db.execute(
                """
                UPDATE documents SET progress=?, working=?
                WHERE user_id=? AND doc_id=? AND original IS NOT NULL
                """,
                (progress.model_dump_json(), working, user_id, doc_id),
            ).rowcount
            if not count:
                raise ValueError("The library document no longer exists.")

    def get_work_progress(self, user_id: str, doc_id: str) -> WorkProgress | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT progress FROM documents WHERE user_id=? AND doc_id=?", (user_id, doc_id)
            ).fetchone()
            return WorkProgress.model_validate_json(row[0]) if row and row[0] else None

    def get_working_dxf(self, user_id: str, doc_id: str) -> bytes | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT working FROM documents WHERE user_id=? AND doc_id=?", (user_id, doc_id)
            ).fetchone()
            return row[0] if row else None

    def get_work_snapshot(
        self, user_id: str, doc_id: str
    ) -> tuple[WorkProgress | None, bytes | None]:
        with self._connection() as db:
            row = db.execute(
                "SELECT progress, working FROM documents WHERE user_id=? AND doc_id=?",
                (user_id, doc_id),
            ).fetchone()
            if not row or not row["progress"]:
                return None, None
            return WorkProgress.model_validate_json(row["progress"]), row["working"]

    def clear_work_progress(self, user_id: str, doc_id: str) -> bool:
        with self._connection() as db:
            cursor = db.execute(
                """
                UPDATE documents SET progress=NULL, working=NULL
                WHERE user_id=? AND doc_id=? AND progress IS NOT NULL
                """,
                (user_id, doc_id),
            )
            return cursor.rowcount == 1
