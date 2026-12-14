"""Exercise the operator's backup command against live and invalid local libraries."""

import io
import os
import sqlite3
import tarfile
import time
from contextlib import closing
from zipfile import ZipFile

import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.local_document_store import LIBRARY_DATABASE, LocalDocumentStore
from cad_dxf_agent.models.work_progress_schema import WorkProgress


def test_backup_captures_committed_wal_during_edit_and_keeps_history(tmp_path, monkeypatch):
    source = tmp_path / "Active #1"
    live = LocalDocumentStore(source)
    monkeypatch.setenv("CAD_LOCAL_LIBRARY_DIR", str(source))
    with closing(sqlite3.connect(live.path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        doc = live.save_document("estimator", "plant.dxf", b"issued")
        work = WorkProgress(
            user_id=doc.user_id, doc_id=doc.doc_id, last_prompt="move", has_working_dxf=True
        )
        edited = tmp_path / "edited.dxf"
        edited.write_bytes(b"approved")
        live.save_work_progress(doc.user_id, doc.doc_id, work, edited)
        writer.execute("UPDATE documents SET working=?", (b"next revision",))
        archive_path = tmp_path / "backup.tgz"
        assert main(["backup-library", "--output", str(archive_path)]) == 0
        writer.commit()

    if os.name == "posix":
        assert archive_path.stat().st_mode & 0o777 == 0o600
    restored_dir = tmp_path / "recovery" / "library"
    restored_dir.mkdir(parents=True)
    with tarfile.open(archive_path, "r:gz") as archive:
        assert archive.getnames() == ["library", "library/" + LIBRARY_DATABASE]
        assert [m.mode for m in archive.getmembers()] == [0o700, 0o600]
        (restored_dir / LIBRARY_DATABASE).write_bytes(
            archive.extractfile("library/" + LIBRARY_DATABASE).read()
        )
    restored = LocalDocumentStore(restored_dir)
    assert restored.get_document(doc.user_id, doc.doc_id).filename == doc.filename
    assert restored.get_file_data(doc.user_id, doc.doc_id) == b"issued"
    assert restored.get_work_snapshot(doc.user_id, doc.doc_id) == (work, b"approved")
    assert live.get_working_dxf(doc.user_id, doc.doc_id) == b"next revision"


def test_empty_library_stream_is_a_recoverable_archive(tmp_path, capsysbinary, monkeypatch):
    live = LocalDocumentStore(tmp_path / "empty")
    monkeypatch.delenv("CAD_LOCAL_LIBRARY_DIR", raising=False)
    assert main(["backup-library", "--library-dir", str(live.path.parent), "--output", "-"]) == 0
    captured = capsysbinary.readouterr()
    assert not captured.err
    with tarfile.open(fileobj=io.BytesIO(captured.out), mode="r:gz") as archive:
        data = archive.extractfile("library/" + LIBRARY_DATABASE).read()
    assert data.startswith(b"SQLite format 3")


@pytest.mark.parametrize("problem", ["missing", "corrupt", "other-db"])
def test_invalid_source_never_publishes_a_backup(tmp_path, problem, capsysbinary):
    source = tmp_path / "source"
    source.mkdir()
    path = source / LIBRARY_DATABASE
    if problem == "corrupt":
        path.write_bytes(b"broken database")
    elif problem == "other-db":
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE unrelated (x)")
    out = tmp_path / "archive.tgz"
    for target in (str(out), "-"):
        assert main(["backup-library", "--library-dir", str(source), "--output", target]) == 2
        captured = capsysbinary.readouterr()
        assert b"Cannot back up" in captured.err and not captured.out
        assert not out.exists()
    assert path.exists() == (problem != "missing")


def test_backup_preserves_existing_files_and_requires_a_source(tmp_path, monkeypatch):
    live = LocalDocumentStore(tmp_path / "library")
    existing = tmp_path / "previous.tgz"
    existing.write_bytes(b"previous archive")
    assert (
        main(["backup-library", "--library-dir", str(live.path.parent), "--output", str(existing)])
        == 2
    )
    assert existing.read_bytes() == b"previous archive"
    monkeypatch.delenv("CAD_LOCAL_LIBRARY_DIR", raising=False)
    out = tmp_path / "backup.tgz"
    assert main(["backup-library", "--output", str(out)]) == 2 and not out.exists()


def test_archive_write_failure_leaves_no_partial_output(tmp_path, monkeypatch):
    live = LocalDocumentStore(tmp_path / "source")
    out = tmp_path / "backup.tgz"
    original_addfile = tarfile.TarFile.addfile

    def fail_database(self, member, fileobj=None):
        if member.isfile():
            raise OSError("simulated disk full")
        return original_addfile(self, member, fileobj)

    monkeypatch.setattr(tarfile.TarFile, "addfile", fail_database)
    assert (
        main(["backup-library", "--library-dir", str(live.path.parent), "--output", str(out)]) == 2
    )
    assert list(tmp_path.iterdir()) == [live.path.parent]


def test_two_publishers_cannot_replace_each_others_backup(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    live = LocalDocumentStore(tmp_path / "source")
    out = tmp_path / "backup.tgz"
    args = ["backup-library", "--library-dir", str(live.path.parent), "--output", str(out)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(main, [args, args])) == [0, 2]
    with tarfile.open(out, "r:gz") as archive:
        restored = tmp_path / LIBRARY_DATABASE
        restored.write_bytes(archive.extractfile("library/" + LIBRARY_DATABASE).read())
    with closing(sqlite3.connect(restored)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT COUNT(*) FROM documents").fetchone() == (0,)


def test_restored_snapshot_keeps_backup_time_and_can_be_zipped(tmp_path):
    live = LocalDocumentStore(tmp_path / "source")
    # A quiet library may have been last edited long before this backup.
    os.utime(live.path, (1_000_000_000, 1_000_000_000))
    archive_path = tmp_path / "library.tgz"
    started = int(time.time())
    assert (
        main(
            [
                "backup-library",
                "--library-dir",
                str(live.path.parent),
                "--output",
                str(archive_path),
            ]
        )
        == 0
    )
    with tarfile.open(archive_path) as archive:
        folder, database = archive.getmembers()
        assert started <= database.mtime <= int(time.time())
        assert folder.mtime == database.mtime
        archive.extractall(tmp_path / "recovery", filter="data")
    restored = tmp_path / "recovery/library" / LIBRARY_DATABASE
    assert int(restored.stat().st_mtime) == database.mtime
    zipped = tmp_path / "recovery.zip"
    with ZipFile(zipped, "w") as output:
        output.write(restored, LIBRARY_DATABASE)
    with ZipFile(zipped) as output:
        assert output.read(LIBRARY_DATABASE) == restored.read_bytes()
