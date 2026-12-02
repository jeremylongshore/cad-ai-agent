"""Document store — ABC + InMemory + GCS implementations for persistent user documents.

Documents are permanently stored per-user, independent of ephemeral sessions.
The local SQLite implementation lives in local_document_store. InMemoryDocumentStore
is for temporary sessions and tests. GCSDocumentStore serves hosted deployments.
"""

from __future__ import annotations

import abc
import base64
import json
import logging
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from cad_dxf_agent.models.document_schema import UserDocument
from cad_dxf_agent.models.work_progress_schema import WorkProgress

logger = logging.getLogger(__name__)

# Storage limits
MAX_DOCUMENTS_PER_USER = 50
MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_TOTAL_STORAGE_BYTES = 100 * 1024 * 1024  # 100 MB per user


class StorageLimitError(Exception):
    """Raised when a storage limit is exceeded."""


class DocumentListUnavailableError(Exception):
    """The store could not read a complete document listing."""


class DocumentStore(abc.ABC):
    """Abstract document store for permanent user documents.

    Implementations must be thread-safe for concurrent access.
    """

    @abc.abstractmethod
    def save_document(
        self,
        user_id: str,
        filename: str,
        data: bytes,
        metadata: dict[str, Any] | None = None,
    ) -> UserDocument:
        """Upload and persist a document. Returns the created UserDocument."""

    @abc.abstractmethod
    def get_document(self, user_id: str, doc_id: str) -> UserDocument | None:
        """Get document metadata by ID, or None if not found."""

    @abc.abstractmethod
    def list_documents(self, user_id: str) -> list[UserDocument]:
        """List all active documents for a user."""

    @abc.abstractmethod
    def delete_document(self, user_id: str, doc_id: str) -> bool:
        """Soft-delete a document. Returns True if found and deleted."""

    @abc.abstractmethod
    def get_file_data(self, user_id: str, doc_id: str) -> bytes | None:
        """Retrieve the raw file bytes for a document."""

    def touch_document(self, user_id: str, doc_id: str) -> bool:
        """Update last_accessed timestamp. Returns True if document exists."""
        return False  # Default no-op; subclasses override for persistence

    def save_work_progress(
        self,
        user_id: str,
        doc_id: str,
        progress: WorkProgress,
        working_dxf_path: Path | None = None,
    ) -> None:
        """Save work-in-progress state for a document.

        Also marks ``has_work_progress`` on the document metadata.
        If *working_dxf_path* is provided, the DXF bytes are persisted
        so they can be restored into a future session.
        """
        return  # Default no-op; subclasses override

    def get_work_progress(self, user_id: str, doc_id: str) -> WorkProgress | None:
        """Load saved work progress, or None if nothing saved."""
        return None

    def get_working_dxf(self, user_id: str, doc_id: str) -> bytes | None:
        """Retrieve the saved working DXF bytes, or None."""
        return None

    def get_work_snapshot(
        self, user_id: str, doc_id: str
    ) -> tuple[WorkProgress | None, bytes | None]:
        """Read the saved progress and any associated drawing for restoration."""
        progress = self.get_work_progress(user_id, doc_id)
        drawing = (
            self.get_working_dxf(user_id, doc_id) if progress and progress.has_working_dxf else None
        )
        return progress, drawing

    def clear_work_progress(self, user_id: str, doc_id: str) -> bool:
        """Remove saved work progress. Returns True if there was something to clear."""
        return False

    def _check_limits(
        self,
        user_id: str,
        file_size: int,
        existing_docs: list[UserDocument],
    ) -> None:
        """Validate storage limits before upload. Raises StorageLimitError."""
        if file_size > MAX_FILE_SIZE_BYTES:
            raise StorageLimitError(
                f"File exceeds maximum size of {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB"
            )

        active_docs = [d for d in existing_docs if d.status == "active"]
        if len(active_docs) >= MAX_DOCUMENTS_PER_USER:
            raise StorageLimitError(f"Document limit reached ({MAX_DOCUMENTS_PER_USER} documents)")

        total_storage = sum(d.file_size_bytes for d in active_docs)
        if total_storage + file_size > MAX_TOTAL_STORAGE_BYTES:
            raise StorageLimitError(
                f"Storage quota exceeded ({MAX_TOTAL_STORAGE_BYTES // (1024 * 1024)} MB limit)"
            )


# ---------------------------------------------------------------------------
# InMemoryDocumentStore (testing)
# ---------------------------------------------------------------------------


class InMemoryDocumentStore(DocumentStore):
    """In-memory document store for testing.

    Stores file data and metadata in dicts. Not durable.
    """

    def __init__(self) -> None:
        self._documents: dict[str, dict[str, UserDocument]] = {}  # user_id -> {doc_id -> doc}
        self._file_data: dict[str, bytes] = {}  # doc_id -> bytes
        # (user_id, doc_id) -> WorkProgress / bytes
        self._work_progress: dict[tuple[str, str], WorkProgress] = {}
        self._working_dxf: dict[tuple[str, str], bytes] = {}
        self._lock = Lock()

    def save_document(
        self,
        user_id: str,
        filename: str,
        data: bytes,
        metadata: dict[str, Any] | None = None,
    ) -> UserDocument:
        with self._lock:
            existing = list((self._documents.get(user_id) or {}).values())
            self._check_limits(user_id, len(data), existing)

            doc = UserDocument(
                user_id=user_id,
                filename=filename,
                file_size_bytes=len(data),
                metadata=metadata or {},
            )

            if user_id not in self._documents:
                self._documents[user_id] = {}
            self._documents[user_id][doc.doc_id] = doc
            self._file_data[doc.doc_id] = data

        logger.info("Stored document")
        return doc

    def get_document(self, user_id: str, doc_id: str) -> UserDocument | None:
        with self._lock:
            user_docs = self._documents.get(user_id, {})
            doc = user_docs.get(doc_id)
        if doc and doc.status == "active":
            return doc
        return None

    def list_documents(self, user_id: str) -> list[UserDocument]:
        with self._lock:
            user_docs = self._documents.get(user_id, {})
            return [d for d in user_docs.values() if d.status == "active"]

    def delete_document(self, user_id: str, doc_id: str) -> bool:
        with self._lock:
            user_docs = self._documents.get(user_id, {})
            doc = user_docs.get(doc_id)
            if doc and doc.status == "active":
                doc.status = "deleted"
                return True
        return False

    def touch_document(self, user_id: str, doc_id: str) -> bool:
        with self._lock:
            user_docs = self._documents.get(user_id, {})
            doc = user_docs.get(doc_id)
            if doc and doc.status == "active":
                doc.touch()
                return True
        return False

    def get_file_data(self, user_id: str, doc_id: str) -> bytes | None:
        doc = self.get_document(user_id, doc_id)
        if doc is None:
            return None
        with self._lock:
            return self._file_data.get(doc_id)

    def save_work_progress(
        self,
        user_id: str,
        doc_id: str,
        progress: WorkProgress,
        working_dxf_path: Path | None = None,
    ) -> None:
        key = (user_id, doc_id)
        with self._lock:
            self._work_progress[key] = progress
            if working_dxf_path and working_dxf_path.exists():
                self._working_dxf[key] = working_dxf_path.read_bytes()
            # Mark on document metadata
            user_docs = self._documents.get(user_id, {})
            doc = user_docs.get(doc_id)
            if doc:
                doc.has_work_progress = True

    def get_work_progress(self, user_id: str, doc_id: str) -> WorkProgress | None:
        with self._lock:
            return self._work_progress.get((user_id, doc_id))

    def get_working_dxf(self, user_id: str, doc_id: str) -> bytes | None:
        with self._lock:
            return self._working_dxf.get((user_id, doc_id))

    def clear_work_progress(self, user_id: str, doc_id: str) -> bool:
        key = (user_id, doc_id)
        with self._lock:
            had = key in self._work_progress
            self._work_progress.pop(key, None)
            self._working_dxf.pop(key, None)
            user_docs = self._documents.get(user_id, {})
            doc = user_docs.get(doc_id)
            if doc:
                doc.has_work_progress = False
            return had


# ---------------------------------------------------------------------------
# GCSDocumentStore (production)
# ---------------------------------------------------------------------------


class GCSDocumentStore(DocumentStore):
    """GCS-backed document store for production.

    Layout:
        gs://{bucket}/{prefix}{user_id}/{doc_id}/original.dxf
        gs://{bucket}/{prefix}{user_id}/{doc_id}/metadata.json
    """

    def __init__(
        self,
        bucket_name: str = "cad-dxf-agent-documents",
        prefix: str = "documents/",
    ):
        self._bucket_name = bucket_name
        self._prefix = prefix
        self._client = None

    def _get_client(self):
        if self._client is None:
            from google.cloud import storage  # type: ignore[attr-defined]

            self._client = storage.Client()
        return self._client

    def _bucket(self):
        return self._get_client().bucket(self._bucket_name)

    def _doc_prefix(self, user_id: str, doc_id: str) -> str:
        return f"{self._prefix}{user_id}/{doc_id}/"

    def save_document(
        self,
        user_id: str,
        filename: str,
        data: bytes,
        metadata: dict[str, Any] | None = None,
    ) -> UserDocument:
        existing = self.list_documents(user_id)
        self._check_limits(user_id, len(data), existing)

        doc = UserDocument(
            user_id=user_id,
            filename=filename,
            file_size_bytes=len(data),
            metadata=metadata or {},
        )
        prefix = self._doc_prefix(user_id, doc.doc_id)
        doc.gcs_path = f"gs://{self._bucket_name}/{prefix}original.dxf"

        try:
            bucket = self._bucket()

            # Upload file
            file_blob = bucket.blob(f"{self._doc_prefix(user_id, doc.doc_id)}original.dxf")
            file_blob.upload_from_string(data, content_type="application/octet-stream")

            # Upload metadata
            meta_blob = bucket.blob(f"{self._doc_prefix(user_id, doc.doc_id)}metadata.json")
            meta_blob.upload_from_string(
                doc.model_dump_json(),
                content_type="application/json",
            )

            logger.info("Stored document in GCS")
        except Exception:
            logger.exception("Failed to upload document to GCS")
            raise

        return doc

    def _get_document_record(self, user_id: str, doc_id: str) -> tuple[UserDocument, int] | None:
        blob = self._bucket().get_blob(f"{self._doc_prefix(user_id, doc_id)}metadata.json")
        if blob is None:
            return None
        # Media downloads can replace blob properties with response headers.
        generation = int(blob.generation)
        doc = UserDocument.model_validate_json(blob.download_as_text())
        return (doc, generation) if doc.status == "active" else None

    def get_document(self, user_id: str, doc_id: str) -> UserDocument | None:
        record = self._get_document_record(user_id, doc_id)
        if record is None:
            return None
        doc, _ = record
        progress = self._bucket().get_blob(f"{self._doc_prefix(user_id, doc_id)}work_progress.json")
        if progress is not None:
            doc.has_work_progress = self._has_progress(progress)
        return doc

    def list_documents(self, user_id: str) -> list[UserDocument]:
        results = []
        progress_states = {}
        try:
            blobs = self._bucket().list_blobs(prefix=f"{self._prefix}{user_id}/")
            for blob in blobs:
                if blob.name.endswith("/work_progress.json"):
                    progress_states[blob.name.rsplit("/", 2)[-2]] = self._has_progress(blob)
                    continue
                if not blob.name.endswith("/metadata.json"):
                    continue
                raw = blob.download_as_bytes()
                try:
                    doc = UserDocument.model_validate_json(raw)
                    if doc.status == "active":
                        results.append(doc)
                except ValidationError as exc:
                    logger.debug("Skipping malformed doc blob %s: %s", blob.name, exc)
        except Exception as exc:
            raise DocumentListUnavailableError("Document listing incomplete.") from exc
        for doc in results:
            doc.has_work_progress = progress_states.get(doc.doc_id, doc.has_work_progress)
        return results

    def _update_metadata(self, user_id: str, doc_id: str, *, delete: bool) -> bool:
        record = self._get_document_record(user_id, doc_id)
        if record is None:
            return False
        doc, generation = record
        if delete:
            doc.status = "deleted"
        else:
            doc.touch()
        blob = self._bucket().blob(f"{self._doc_prefix(user_id, doc_id)}metadata.json")
        blob.upload_from_string(
            doc.model_dump_json(),
            content_type="application/json",
            if_generation_match=generation,
        )
        return True

    def delete_document(self, user_id: str, doc_id: str) -> bool:
        return self._update_metadata(user_id, doc_id, delete=True)

    def touch_document(self, user_id: str, doc_id: str) -> bool:
        try:
            return self._update_metadata(user_id, doc_id, delete=False)
        except Exception:
            # Recording access is best effort. A later edit or deletion takes precedence.
            logger.warning("Failed to touch document in GCS", exc_info=True)
            return False

    def get_file_data(self, user_id: str, doc_id: str) -> bytes | None:
        if self._get_document_record(user_id, doc_id) is None:
            return None
        file_blob = self._bucket().blob(f"{self._doc_prefix(user_id, doc_id)}original.dxf")
        if not file_blob.exists():
            return None
        return bytes(file_blob.download_as_bytes())

    @staticmethod
    def _has_progress(blob: Any) -> bool:
        # Legacy progress objects have no custom metadata and always represent a save.
        return (blob.metadata or {}).get("cad-work-state") != "cleared"

    @staticmethod
    def _publish_progress(bucket: Any, key: str, previous: Any, record: dict[str, Any]) -> None:
        # Contents and badge are replaced together. A concurrent change rejects this write.
        blob = bucket.blob(key)
        publication_id = uuid4().hex
        blob.metadata = {
            "cad-work-state": "saved" if record["progress"] is not None else "cleared",
            "cad-publication-id": publication_id,
        }
        try:
            blob.upload_from_string(
                json.dumps(record, separators=(",", ":")),
                content_type="application/json",
                if_generation_match=int(previous.generation) if previous is not None else 0,
            )
        except Exception:
            # A transport error can arrive after GCS has committed the write.
            current = bucket.get_blob(key)
            if (
                current is None
                or (current.metadata or {}).get("cad-publication-id") != publication_id
            ):
                raise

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
        if self._get_document_record(user_id, doc_id) is None:
            raise ValueError("The library document no longer exists.")

        bucket = self._bucket()
        key = f"{self._doc_prefix(user_id, doc_id)}work_progress.json"
        previous = bucket.get_blob(key)
        encoded = None
        if working_dxf_path is not None:
            drawing = working_dxf_path.read_bytes()
            if not drawing:
                raise ValueError("The edited drawing is empty.")
            encoded = base64.b64encode(drawing).decode("ascii")

        self._publish_progress(
            bucket,
            key,
            previous,
            {
                "snapshot_version": 1,
                "progress": progress.model_dump(mode="json"),
                "working_dxf": encoded,
            },
        )

    def get_work_snapshot(
        self, user_id: str, doc_id: str
    ) -> tuple[WorkProgress | None, bytes | None]:
        bucket = self._bucket()
        prefix = self._doc_prefix(user_id, doc_id)
        blob = bucket.get_blob(f"{prefix}work_progress.json")
        if blob is None:
            return None, None
        record = json.loads(blob.download_as_text())
        if "snapshot_version" in record:
            if record["snapshot_version"] != 1:
                raise ValueError("Unknown hosted work snapshot version.")
            progress_data, encoded = record["progress"], record["working_dxf"]
            if progress_data is None and encoded is None:
                return None, None
            progress = WorkProgress.model_validate(progress_data)
            working = base64.b64decode(encoded, validate=True) if encoded is not None else None
            if progress.has_working_dxf != (working is not None) or working == b"":
                raise ValueError("The saved progress and working DXF do not match.")
        else:
            progress = WorkProgress.model_validate(record)
            drawing = bucket.get_blob(f"{prefix}working.dxf") if progress.has_working_dxf else None
            working = bytes(drawing.download_as_bytes()) if drawing is not None else None

        if (progress.user_id, progress.doc_id) != (user_id, doc_id):
            raise ValueError("Saved progress belongs to another document.")
        return progress, working

    def get_work_progress(self, user_id: str, doc_id: str) -> WorkProgress | None:
        return self.get_work_snapshot(user_id, doc_id)[0]

    def get_working_dxf(self, user_id: str, doc_id: str) -> bytes | None:
        return self.get_work_snapshot(user_id, doc_id)[1]

    def clear_work_progress(self, user_id: str, doc_id: str) -> bool:
        bucket = self._bucket()
        prefix = self._doc_prefix(user_id, doc_id)
        key = f"{prefix}work_progress.json"
        previous = bucket.get_blob(key)
        had_progress = previous is not None and self._has_progress(previous)
        if had_progress:
            self._publish_progress(
                bucket,
                key,
                previous,
                {
                    "snapshot_version": 1,
                    "progress": None,
                    "working_dxf": None,
                },
            )
        # The marker already hides the old pair. A retry can finish legacy cleanup.
        legacy = bucket.get_blob(f"{prefix}working.dxf")
        if legacy is not None:
            legacy.delete(if_generation_match=int(legacy.generation))
            return True
        return had_progress
