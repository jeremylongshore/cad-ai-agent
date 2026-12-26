"""The hosted progress object is the publication boundary for metadata and DXF bytes."""

import json
from unittest.mock import Mock

import pytest

from cad_dxf_agent.core.document_store import GCSDocumentStore
from cad_dxf_agent.models.document_schema import UserDocument
from cad_dxf_agent.models.work_progress_schema import WorkProgress


@pytest.fixture
def hosted(monkeypatch):
    store = GCSDocumentStore()
    doc = UserDocument(
        user_id="one",
        filename="source.dxf",
        file_size_bytes=6,
        last_accessed="2020-01-01T00:00:00+00:00",
    )
    prefix = f"documents/one/{doc.doc_id}/"
    bucket = Mock()
    objects = {}

    def blob(name):
        result = Mock()
        result.name = name
        result.exists.side_effect = lambda: name in objects
        generation, metadata, data = objects.get(name, (0, {}, b""))
        result.generation = generation
        result.metadata = metadata

        def read_text():
            # The SDK refreshes properties from media response headers.
            result.generation = None
            return data.decode()

        result.download_as_text.side_effect = read_text
        result.download_as_bytes.return_value = data

        def write(value, *, content_type, if_generation_match=None):
            current = objects.get(name, (0, {}, b""))[0]
            if if_generation_match is not None and if_generation_match != current:
                raise RuntimeError("generation mismatch")
            objects[name] = (current + 1, result.metadata, value.encode())

        def delete(*, if_generation_match):
            assert if_generation_match == objects[name][0]
            del objects[name]

        result.upload_from_string.side_effect = write
        result.delete.side_effect = delete
        return result

    objects[prefix + "metadata.json"] = (1, {}, doc.model_dump_json().encode())
    objects[prefix + "original.dxf"] = (1, {}, b"source")
    bucket.blob.side_effect = blob
    bucket.get_blob.side_effect = lambda name: blob(name) if name in objects else None
    bucket.list_blobs.side_effect = lambda prefix: [
        blob(k) for k in objects if k.startswith(prefix)
    ]
    monkeypatch.setattr(store, "_bucket", lambda: bucket)
    return store, doc, prefix, objects, bucket


def test_atomic_save_and_retry_preserve_legacy_work(hosted, tmp_path, monkeypatch):
    store, doc, prefix, objects, bucket = hosted
    identity = ("one", doc.doc_id)
    key = prefix + "work_progress.json"
    legacy = WorkProgress(user_id="one", doc_id=doc.doc_id, last_prompt="old", has_working_dxf=True)
    objects[key] = (4, {}, legacy.model_dump_json().encode())
    objects[prefix + "working.dxf"] = (1, {}, b"old geometry")
    assert store.get_work_snapshot(*identity) == (legacy, b"old geometry")
    previous = bucket.get_blob(key)
    newer = legacy.model_copy(update={"last_prompt": "new"})
    path = tmp_path / "edit.dxf"
    path.write_bytes(b"new DXF\x00\xff")
    before = objects.copy()
    make_blob = bucket.blob.side_effect

    def offline(name):
        result = make_blob(name)
        if name == key:
            result.upload_from_string.side_effect = OSError("upload interrupted")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(bucket.blob, "side_effect", offline)
        with pytest.raises(OSError, match="interrupted"):
            store.save_work_progress(*identity, newer, path)
    assert objects == before
    store.save_work_progress(*identity, newer, path)
    assert [k for k in objects if objects[k] != before.get(k)] == [key]
    assert store.get_work_snapshot(*identity) == (newer, path.read_bytes())
    assert store.get_working_dxf(*identity) == path.read_bytes()
    assert store.get_document(*identity).has_work_progress
    assert store.list_documents("one")[0].has_work_progress

    with pytest.raises(RuntimeError, match="generation mismatch"):
        store._publish_progress(
            bucket, key, previous, {"snapshot_version": 1, "progress": None, "working_dxf": None}
        )
    assert store.get_work_progress(*identity) == newer


def test_history_only_and_clear_supersede_old_bytes(hosted):
    store, doc, prefix, objects, _ = hosted
    identity = ("one", doc.doc_id)
    objects[prefix + "working.dxf"] = (2, {}, b"old drawing")
    history = WorkProgress(user_id="one", doc_id=doc.doc_id, last_prompt="inspect")
    store.save_work_progress(*identity, history)
    assert store.get_work_snapshot(*identity) == (history, None)
    assert store.clear_work_progress(*identity)
    assert not store.clear_work_progress(*identity)
    assert prefix + "working.dxf" not in objects
    assert store.get_work_snapshot(*identity) == (None, None)
    assert not store.get_document(*identity).has_work_progress
    assert not store.list_documents("one")[0].has_work_progress
    assert store.get_file_data(*identity) == b"source"
    store.save_work_progress(*identity, history)
    assert store.get_work_snapshot(*identity) == (history, None)


def test_reject_incomplete_or_misbound_snapshot(hosted, tmp_path):
    store, doc, prefix, objects, _ = hosted
    identity = ("one", doc.doc_id)
    key = prefix + "work_progress.json"
    progress = WorkProgress(user_id="one", doc_id=doc.doc_id, has_working_dxf=True)
    with pytest.raises(ValueError, match="together"):
        store.save_work_progress(*identity, progress)
    with pytest.raises(ValueError, match="another document"):
        store.save_work_progress("other", doc.doc_id, progress)
    with pytest.raises(FileNotFoundError):
        store.save_work_progress(*identity, progress, tmp_path / "missing.dxf")
    assert key not in objects
    record = {"snapshot_version": 1, "progress": progress.model_dump(), "working_dxf": None}
    objects[key] = (1, {}, json.dumps(record).encode())
    with pytest.raises(ValueError, match="do not match"):
        store.get_work_snapshot(*identity)


def test_lost_acknowledgment_is_confirmed_from_the_committed_object(hosted, monkeypatch):
    store, doc, prefix, objects, bucket = hosted
    make_blob = bucket.blob.side_effect

    def lost_ack(name):
        result = make_blob(name)
        write = result.upload_from_string.side_effect

        def commit_then_disconnect(*args, **kwargs):
            write(*args, **kwargs)
            raise OSError("response lost")

        result.upload_from_string.side_effect = commit_then_disconnect
        return result

    monkeypatch.setattr(bucket.blob, "side_effect", lost_ack)
    progress = WorkProgress(user_id="one", doc_id=doc.doc_id, last_prompt="inspect")
    store.save_work_progress("one", doc.doc_id, progress)
    assert store.get_work_snapshot("one", doc.doc_id) == (progress, None)
    assert objects[prefix + "work_progress.json"][0] == 1


@pytest.mark.parametrize("concurrent_change", ["delete", "update"])
def test_stale_touch_preserves_newer_metadata(hosted, monkeypatch, concurrent_change):
    store, doc, prefix, objects, bucket = hosted
    second = GCSDocumentStore()
    monkeypatch.setattr(second, "_bucket", lambda: bucket)
    identity = ("one", doc.doc_id)
    touch = UserDocument.touch

    def interleave(record):
        touch(record)
        if concurrent_change == "delete":
            assert second.delete_document(*identity)
        else:
            newer = doc.model_copy(update={"filename": "reviewed.dxf"})
            bucket.blob(prefix + "metadata.json").upload_from_string(
                newer.model_dump_json(), content_type="application/json", if_generation_match=1
            )

    monkeypatch.setattr(UserDocument, "touch", interleave)
    assert not store.touch_document(*identity)
    assert objects[prefix + "metadata.json"][0] == 2
    if concurrent_change == "delete":
        assert store.get_document(*identity) is None
        assert store.list_documents("one") == []
        assert store.get_file_data(*identity) is None
    else:
        assert store.get_document(*identity).filename == "reviewed.dxf"


def test_hosted_touch_updates_only_the_access_time(hosted):
    store, doc, prefix, objects, _ = hosted
    identity = ("one", doc.doc_id)
    assert store.touch_document(*identity)
    updated = store.get_document(*identity)
    assert updated.last_accessed > doc.last_accessed
    assert updated.model_dump(exclude={"last_accessed"}) == doc.model_dump(
        exclude={"last_accessed"}
    )
    assert objects[prefix + "metadata.json"][0] == 2
    assert store.delete_document(*identity)
    assert not store.touch_document(*identity)
    assert not store.delete_document(*identity)
