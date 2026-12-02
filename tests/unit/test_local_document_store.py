"""Persistence and quota guarantees of the single-user SQLite library."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from cad_dxf_agent.core import document_store
from cad_dxf_agent.core.local_document_store import LocalDocumentStore
from cad_dxf_agent.models.work_progress_schema import WorkProgress


def test_restart_isolation_and_atomic_snapshot(tmp_path):
    directory = tmp_path / "library"
    first = LocalDocumentStore(directory)
    doc = first.save_document("one", "plan.dxf", b"original", {"units": "mm"})
    path = tmp_path / "edited.dxf"
    path.write_bytes(b"first revision")
    progress = WorkProgress(
        user_id="one", doc_id=doc.doc_id, last_prompt="move", has_working_dxf=True
    )
    first.save_work_progress("one", doc.doc_id, progress, path)
    store = LocalDocumentStore(directory)
    (info,) = store.list_documents("one")
    assert info.has_work_progress and info.metadata == {"units": "mm"}
    assert store.get_file_data("one", doc.doc_id) == b"original"
    assert store.get_work_snapshot("one", doc.doc_id) == (progress, b"first revision")
    assert store.list_documents("two") == []
    assert store.get_document("two", doc.doc_id) is None
    assert store.get_file_data("two", doc.doc_id) is None
    assert store.get_work_snapshot("two", doc.doc_id) == (None, None)
    assert not store.touch_document("two", doc.doc_id)
    assert not store.clear_work_progress("two", doc.doc_id)
    assert not store.delete_document("two", doc.doc_id)
    with pytest.raises(ValueError, match="another document"):
        store.save_work_progress("two", doc.doc_id, progress, path)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        store.save_work_progress(
            "one", doc.doc_id, progress.model_copy(update={"last_prompt": "later"}), path
        )
    assert store.get_work_snapshot("one", doc.doc_id) == (progress, b"first revision")
    assert store.touch_document("one", doc.doc_id)
    assert store.get_document("one", doc.doc_id).last_accessed > info.last_accessed
    assert store.clear_work_progress("one", doc.doc_id)
    assert store.get_working_dxf("one", doc.doc_id) is None
    assert not store.get_document("one", doc.doc_id).has_work_progress
    assert store.delete_document("one", doc.doc_id)
    assert not store.delete_document("one", doc.doc_id)
    assert store.get_file_data("one", doc.doc_id) is None
    assert store.list_documents("one") == []


def test_quota_is_atomic_across_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(document_store, "MAX_DOCUMENTS_PER_USER", 3)
    stores = [LocalDocumentStore(tmp_path) for _ in range(8)]

    def upload(store):
        try:
            return store.save_document("one", "drawing.dxf", b"123").doc_id
        except document_store.StorageLimitError:
            return None

    with ThreadPoolExecutor(max_workers=8) as executor:
        ids = [value for value in executor.map(upload, stores) if value]
    assert len(set(ids)) == 3
    assert {d.doc_id for d in stores[0].list_documents("one")} == set(ids)
    assert stores[0].delete_document("one", ids[0])
    assert upload(stores[-1])
    monkeypatch.setattr(document_store, "MAX_FILE_SIZE_BYTES", 3)
    with pytest.raises(document_store.StorageLimitError, match="maximum size"):
        stores[0].save_document("two", "large.dxf", b"1234")
    monkeypatch.setattr(document_store, "MAX_TOTAL_STORAGE_BYTES", 4)
    stores[0].save_document("two", "ok.dxf", b"123")
    with pytest.raises(document_store.StorageLimitError, match="quota"):
        stores[1].save_document("two", "another.dxf", b"12")


def test_database_write_failure_preserves_metadata_and_drawing(tmp_path):
    import sqlite3
    from contextlib import closing

    store = LocalDocumentStore(tmp_path)
    doc = store.save_document("one", "original.dxf", b"original")
    progress = WorkProgress(
        user_id="one", doc_id=doc.doc_id, last_prompt="first", has_working_dxf=True
    )
    working = tmp_path / "work.dxf"
    working.write_bytes(b"first drawing")
    store.save_work_progress("one", doc.doc_id, progress, working)
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("""
            CREATE TRIGGER interrupt_write AFTER UPDATE OF working ON documents
            BEGIN SELECT RAISE(ABORT, 'interrupted'); END
        """)
    working.write_bytes(b"later drawing")
    with pytest.raises(sqlite3.DatabaseError, match="interrupted"):
        store.save_work_progress(
            "one", doc.doc_id, progress.model_copy(update={"last_prompt": "later"}), working
        )
    assert LocalDocumentStore(tmp_path).get_work_snapshot("one", doc.doc_id) == (
        progress,
        b"first drawing",
    )
