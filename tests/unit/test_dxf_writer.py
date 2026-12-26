"""Tests for dxf_writer — save-as and copy operations."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import ezdxf
import pytest
from ezdxf.document import Drawing

from cad_dxf_agent.core.dxf_writer import copy_dxf_for_editing, save_as_new_dxf
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType


class TestSaveAsNewDxf:
    def test_save_as_new_dxf_succeeds(self, sample_dxf, tmp_path):
        """Save-as creates a valid new DXF at the output path."""
        output = tmp_path / "output" / "result.dxf"
        result = save_as_new_dxf(sample_dxf, output)

        assert result == output
        assert output.exists()
        # Verify it's a valid DXF
        doc = ezdxf.readfile(str(output))
        assert doc is not None

    def test_save_as_same_path_raises_valueerror(self, sample_dxf):
        """Overwriting the source file is blocked."""
        with pytest.raises(ValueError, match="must differ"):
            save_as_new_dxf(sample_dxf, sample_dxf)

    def test_save_as_creates_parent_dirs(self, sample_dxf, tmp_path):
        """Nested output directories are created automatically."""
        output = tmp_path / "deep" / "nested" / "dir" / "out.dxf"
        assert not output.parent.exists()

        result = save_as_new_dxf(sample_dxf, output)
        assert result.exists()

    def test_save_as_preserves_entities(self, sample_dxf, tmp_path):
        """Round-trip: saved DXF retains the same entities."""
        output = tmp_path / "round_trip.dxf"
        save_as_new_dxf(sample_dxf, output)

        original = ezdxf.readfile(str(sample_dxf))
        saved = ezdxf.readfile(str(output))

        orig_count = len(list(original.modelspace()))
        saved_count = len(list(saved.modelspace()))
        assert saved_count == orig_count

    def test_save_as_does_not_modify_source(self, sample_dxf, tmp_path):
        """Source file bytes are unchanged after save-as."""
        original_bytes = sample_dxf.read_bytes()
        output = tmp_path / "out.dxf"
        save_as_new_dxf(sample_dxf, output)
        assert sample_dxf.read_bytes() == original_bytes


class TestCopyDxfForEditing:
    def test_copy_round_trip(self, sample_dxf, tmp_path):
        """Copy produces a byte-identical working copy."""
        work = tmp_path / "work.dxf"
        result = copy_dxf_for_editing(sample_dxf, work)

        assert result == work
        assert work.exists()
        assert work.read_bytes() == sample_dxf.read_bytes()

    def test_copy_same_path_raises(self, sample_dxf):
        """Copying to the same path is blocked."""
        with pytest.raises(ValueError, match="must differ"):
            copy_dxf_for_editing(sample_dxf, sample_dxf)


@pytest.mark.parametrize("writer", ["engine", "save_as", "copy"])
@pytest.mark.parametrize("alias", ["same", "symbolic", "hard"])
def test_native_writers_protect_every_source_alias(sample_dxf, tmp_path, writer, alias):
    original = sample_dxf.read_bytes()
    target = sample_dxf if alias == "same" else tmp_path / "alias.dxf"
    if alias == "symbolic":
        target.symlink_to(sample_dxf)
    elif alias == "hard":
        os.link(sample_dxf, target)

    with pytest.raises(ValueError, match="must differ"):
        if writer == "engine":
            EditEngine(sample_dxf).save(target)
        elif writer == "save_as":
            save_as_new_dxf(sample_dxf, target)
        else:
            copy_dxf_for_editing(sample_dxf, target)
    assert sample_dxf.samefile(target)
    assert sample_dxf.read_bytes() == original


@pytest.mark.parametrize("writer", ["engine", "save_as", "copy"])
def test_interrupted_native_write_preserves_delivery_and_retries(
    sample_dxf, tmp_path, monkeypatch, writer
):
    original = sample_dxf.read_bytes()
    output = tmp_path / "delivered.dxf"
    output.write_bytes(original)
    output.chmod(0o600)
    engine = EditEngine(sample_dxf)
    line = engine.msp.query("LINE").first
    start = line.dxf.start
    change = EditOperation(
        op_type=OpType.MOVE_ENTITY, target_handle=line.dxf.handle, params={"dx": 5, "dy": 0}
    )
    assert engine.apply_changeset(ChangeSet(operations=[change]))[0].success

    def save():
        if writer == "engine":
            return engine.save(output)
        if writer == "save_as":
            return save_as_new_dxf(sample_dxf, output)
        return copy_dxf_for_editing(sample_dxf, output)

    def fail_write(source, destination):
        Path(destination).write_bytes(b"unfinished")
        if isinstance(source, Drawing):
            source.filename = str(destination)
        raise OSError("interrupted write")

    with monkeypatch.context() as patch:
        if writer == "copy":
            patch.setattr(shutil, "copy2", fail_write)
        else:
            patch.setattr(Drawing, "saveas", fail_write)
        with pytest.raises(OSError, match="interrupted write"):
            save()
    assert output.read_bytes() == original
    assert Path(engine.doc.filename) == sample_dxf
    assert save() == output
    reopened = ezdxf.readfile(output)
    assert reopened.entitydb[line.dxf.handle].dxf.start.x == start.x + (
        5 if writer == "engine" else 0
    )
    if writer == "engine":
        assert Path(engine.doc.filename) == output
    if writer == "copy":
        assert output.read_bytes() == original
        assert output.stat().st_mtime_ns == sample_dxf.stat().st_mtime_ns
    elif os.name == "posix":
        assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert sample_dxf.read_bytes() == original


def test_save_after_changing_directory_protects_original_and_supports_plain_filesystems(
    sample_dxf, tmp_path, monkeypatch
):
    original = sample_dxf.read_bytes()
    monkeypatch.chdir(tmp_path)
    engine = EditEngine(sample_dxf.name)
    target_dir = tmp_path / "exports"
    target_dir.mkdir()
    monkeypatch.chdir(target_dir)

    def unsupported_link(*args):
        raise OSError("This filesystem has no hard links")

    monkeypatch.setattr(os, "link", unsupported_link)
    with pytest.raises(ValueError, match="must differ"):
        engine.save(sample_dxf)
    output = Path("edited.dxf")
    assert engine.save(output) == output
    assert len(ezdxf.readfile(output).modelspace()) == len(engine.msp)
    assert sample_dxf.read_bytes() == original


def test_engine_rechecks_source_alias_before_publishing(sample_dxf, tmp_path, monkeypatch):
    engine = EditEngine(sample_dxf)
    original = sample_dxf.read_bytes()
    output = tmp_path / "other.dxf"
    saveas = engine.doc.saveas

    def link_destination_mid_save(filename):
        saveas(filename)
        os.link(sample_dxf, output)

    monkeypatch.setattr(engine.doc, "saveas", link_destination_mid_save)
    with pytest.raises(ValueError, match="must differ"):
        engine.save(output)
    assert output.samefile(sample_dxf)
    assert sample_dxf.read_bytes() == original
    assert Path(engine.doc.filename) == sample_dxf
