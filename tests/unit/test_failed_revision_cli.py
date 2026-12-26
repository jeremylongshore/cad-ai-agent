import json
import os
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.main import main
from tests.helpers.comparison_factory import make_moved_entity_pair


def drawings(directory, partial):
    original, revised = directory / "before.dxf", directory / "after.dxf"
    doc = ezdxf.new()
    line = doc.modelspace().add_line((0, 0), (10, 0))
    doc.saveas(original)
    if partial:
        line.translate(2, 0, 0)
    # An unbound external definition cannot be delivered in a standalone DXF.
    doc.blocks.new("NEW-FITTING", dxfattribs={"flags": 4, "xref_path": "supplier.dxf"})
    doc.modelspace().add_blockref("NEW-FITTING", (30, 30))
    doc.saveas(revised)
    return original, revised


@pytest.mark.parametrize("partial", [False, True])
def test_failed_approved_apply_preserves_output_and_inputs(tmp_path, capsys, partial):
    before, after = drawings(tmp_path, partial)
    saved = [p.read_bytes() for p in (before, after)]
    output = tmp_path / "deliverable.dxf"
    output.write_bytes(b"previous successful output")
    assert main(["apply", str(before), str(after), "--approve-all", "--output", str(output)]) == 2
    streams = capsys.readouterr()
    assert "NEW-FITTING" in streams.err
    assert output.read_bytes() == b"previous successful output"
    assert [p.read_bytes() for p in (before, after)] == saved


@pytest.mark.parametrize("partial", [False, True])
def test_bundle_exposes_failure_receipt_and_only_labels_partial_geometry(tmp_path, capsys, partial):
    before, after = drawings(tmp_path, partial)
    out = tmp_path / "report"
    assert main(["bundle", str(before), str(after), "--approve-all", "--output-dir", str(out)]) == 2
    streams = capsys.readouterr()
    assert "NEW-FITTING" in streams.err
    assert not list(out.glob("master.updated.*"))
    metadata = json.loads((out / "run_metadata.json").read_text())
    receipt = json.loads((out / "apply_result.json").read_text())
    assert metadata["failure_count"] == 1 and metadata["success_count"] == int(partial)
    assert metadata["apply_outcome"] == ("partial" if partial else "failed")
    assert any(("NEW-FITTING" in (op["error"] or "")) for op in receipt["applied"])
    if partial:
        candidate = out / metadata["partial_drawing"]
        assert candidate.name.startswith("master.partial.")
        line = ezdxf.readfile(candidate).modelspace().query("LINE").first
        assert tuple(line.dxf.start) == (2, 0, 0)
    else:
        assert metadata["partial_drawing"] is None and not list(out.glob("master.partial.*"))


@pytest.mark.parametrize("role", ["master", "revision"])
@pytest.mark.parametrize("alias", ["direct", "hardlink", "symlink"])
def test_apply_refuses_either_input_as_output(tmp_path, capsys, role, alias):
    master, revision = make_moved_entity_pair(tmp_path)
    source = master if role == "master" else revision
    output = tmp_path / "delivery.dxf"
    if alias == "direct":
        output = source
    elif alias == "hardlink":
        output.hardlink_to(source)
    else:
        output.symlink_to(source)

    before = [p.read_bytes() for p in (master, revision)]
    assert (
        main(["apply", str(master), str(revision), "--approve-all", "--output", str(output)]) == 2
    )
    assert "output file must differ" in capsys.readouterr().err
    assert [p.read_bytes() for p in (master, revision)] == before
    assert output.samefile(source)


@pytest.mark.parametrize(
    ("command", "artifact"),
    [("diff", "diff_overlay.dxf"), ("dry-run", "changelog.txt"), ("bundle", "run_metadata.json")],
)
def test_revision_output_directory_collision_preserves_every_file(tmp_path, command, artifact):
    master, revision = make_moved_entity_pair(tmp_path)
    out = tmp_path / "delivery"
    out.mkdir()
    if command == "diff":
        master = master.rename(out / artifact)
    elif command == "dry-run":
        (out / artifact).symlink_to(revision)
    else:
        (out / artifact).hardlink_to(revision)
    (out / "changelog.json").write_bytes(b"previous report")
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    sources = [p.read_bytes() for p in (master, revision)]
    args = [command, str(master), str(revision), "--output-dir", str(out)]
    if command == "bundle":
        args.append("--approve-all")
    assert main(args) == 2
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    assert [p.read_bytes() for p in (master, revision)] == sources


def test_failed_bundle_writer_preserves_prior_delivery(tmp_path, monkeypatch):
    master, revision = make_moved_entity_pair(tmp_path)
    out = tmp_path / "bundle"
    args = ["bundle", str(master), str(revision), "--approve-all", "--output-dir", str(out)]
    assert main(args) == 1
    prior = {p.name: p.read_bytes() for p in out.iterdir()}
    write_text = Path.write_text

    def interrupted(path, *args, **kwargs):
        if path.name == "run_metadata.json":
            path.write_bytes(b"interrupted")
            raise OSError("metadata write failed")
        return write_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", interrupted)
    assert main(args) == 2
    assert {p.name: p.read_bytes() for p in out.iterdir()} == prior


def test_bundle_publication_failure_restores_prior_delivery(tmp_path, monkeypatch):
    master, revision = make_moved_entity_pair(tmp_path)
    out = tmp_path / "bundle"
    args = ["bundle", str(master), str(revision), "--approve-all", "--output-dir", str(out)]
    assert main(args) == 1
    prior = {p.name: p.read_bytes() for p in out.iterdir()}
    replace = os.replace
    published = []

    def locked_file(source, destination):
        if destination.parent == out:
            published.append(destination.name)
            if len(published) == 3:
                raise PermissionError("destination is open in another application")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", locked_file)
    assert main(args) == 2
    assert len(published) >= 3
    assert {p.name: p.read_bytes() for p in out.iterdir()} == prior


def test_overlapping_publishers_cannot_mix_reports(tmp_path, monkeypatch):
    from threading import Event, Thread

    from cad_dxf_agent.core.save_as import staged_artifacts

    out = tmp_path / "reports"
    started, resume = Event(), Event()
    errors = []
    replace = os.replace

    def pause_first(source, destination):
        if destination.parent == out and not started.is_set():
            started.set()
            if not resume.wait(10):
                raise TimeoutError("second publisher did not finish")
        return replace(source, destination)

    def publish(version):
        with staged_artifacts(out) as work:
            for name in ("a", "b"):
                (work / name).write_text(version)

    def first():
        try:
            publish("first")
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(os, "replace", pause_first)
    thread = Thread(target=first)
    thread.start()
    try:
        assert started.wait(10)
        with pytest.raises(FileExistsError, match="publication already reserved"):
            publish("second")
    finally:
        resume.set()
        thread.join(10)
    assert not thread.is_alive() and not errors
    assert {p.name: p.read_text() for p in out.iterdir()} == {"a": "first", "b": "first"}
    publish("second")
    assert {p.name: p.read_text() for p in out.iterdir()} == {"a": "second", "b": "second"}
