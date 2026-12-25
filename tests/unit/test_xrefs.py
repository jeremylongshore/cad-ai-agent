"""Every reference is measured against a real saved DXF and its native handles."""

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import ezdxf
import pytest
from ezdxf import units, xref

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import xref_graph
from cad_dxf_agent.core.comparison.geometry import extract_snapshots
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.xref_graph import XrefRequest, resolve_xrefs

SETS = Path(__file__).parents[1] / "fixtures/revision/xrefs"


def project(path, **kwargs):
    return resolve_xrefs(XrefRequest(host="site.dxf", root=path, **kwargs))


def read_set(name, **kwargs):
    return resolve_xrefs(XrefRequest(host="site.dxf", archive=SETS / name, **kwargs))


def endpoints(ref, line):
    def transform(point):
        return tuple(
            sum(v * w for v, w in zip(axis, (*point, 1), strict=True)) for axis in ref.to_host
        )

    return [transform(line.dxf.start), transform(line.dxf.end)]


def test_relocate_diamond_and_read_independent_endpoints(tmp_path):
    expected = read_set("repaired.zip")
    assert (expected.resolved, expected.unresolved, expected.excluded_overlays) == (4, 0, 1)
    assert len(expected.drawings) == 4
    assert expected.coverage == "complete" and expected.quantity_gaps == {}
    folder = tmp_path / "relocated"
    with ZipFile(SETS / "repaired.zip") as archive:
        archive.extractall(folder)
    assert project(folder) == expected
    moved = folder.rename(tmp_path / "moved again")
    assert project(moved) == expected
    for source in expected.drawings:
        assert hashlib.sha256((moved / source.path).read_bytes()).hexdigest() == source.sha256
    frame, first, background, second, survey = expected.references
    assert frame.recorded_path == r"discipline\frame.dxf"
    assert first.target == second.target == "steel/rail.dxf"
    assert first.instance[:-1] == frame.instance and first.instance != second.instance
    assert first.source.handle == frame.source.handle
    assert first.source.source_sha256 != frame.source.source_sha256
    assert first.scale == (-1, 1, 1)
    line = ezdxf.readfile(moved / first.target).modelspace()[0]
    a, b = endpoints(first, line)
    assert a == pytest.approx((90, 206, 0))
    assert b == pytest.approx((90, 198, 0))
    assert endpoints(second, line) == [(15, 18, 0), (19, 18, 0)]
    assert background.kind == survey.kind == "overlay"
    assert background.status == "nested_overlay" and background.to_host is None
    assert survey.status == "resolved" and survey.target == "survey/rail.dxf"
    assert ezdxf.readfile(moved / survey.target).layers.get("Survey").is_locked()


def test_cycle_paths_preserve_siblings_and_label_quantity_exceptions():
    graph = read_set("circular.zip")
    assert graph.coverage == "incomplete" and graph.unresolved == 5
    assert graph.quantity_gaps == {"Model": (2, 5, 7, 8, 9)}
    assert graph.references[2].cycle == (
        "site.dxf",
        "discipline/frame.dxf",
        "steel/rail.dxf",
        "site.dxf",
    )
    assert graph.references[5].cycle == ("site.dxf", "steel/rail.dxf", "site.dxf")
    assert graph.references[7].cycle == ("site.dxf", "site.dxf")
    assert graph.references[7].status == "self_reference"
    assert graph.references[8].status == "absolute_path"
    assert graph.references[9].status == "missing"  # two matching basenames, no path match
    assert [r.block for r in graph.references if r.status == "resolved"] == [
        "Frame",
        "Steel",
        "Rail",
        "Survey",
    ]


def test_exact_remap_ambiguous_remap_and_unloaded_overlay():
    source = r"C:\Issued\survey.dxf"
    mapped = read_set("circular.zip", remaps=((source, "survey/rail.dxf"),))
    ref = mapped.references[8]
    assert ref.remapped and ref.status == "resolved" and ref.target == "survey/rail.dxf"
    ambiguous = read_set(
        "circular.zip", remaps=((source, "steel/rail.dxf"), (source, "survey/rail.dxf"))
    )
    assert ambiguous.references[8].status == "ambiguous"
    outside = read_set("circular.zip", remaps=((source, "../outside.dxf"),))
    assert outside.references[8].status == "outside_root"
    unloaded = read_set("repaired.zip", unloaded=(("site.dxf", "Survey"),))
    assert unloaded.references[-1].status == "unloaded"
    assert unloaded.quantity_gaps == {"Model": (4,)}
    assert "survey/rail.dxf" not in [s.path for s in unloaded.drawings]
    with pytest.raises(ReviewError, match="did not match"):
        read_set("repaired.zip", unloaded=(("site.dxf", "Unknown"),))


def test_external_paths_and_aliases_never_open_unapproved_sources(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    external = tmp_path / "external.dxf"
    ezdxf.new().saveas(external)
    (root / "linked.dxf").symlink_to(external)
    (root / "linked-folder").symlink_to(tmp_path, target_is_directory=True)
    (root / "bad.dxf").write_bytes(b"not a DXF")
    doc = ezdxf.new()
    for i, filename in enumerate(
        (
            "../external.dxf",
            str(external),
            r"\\server\share\external.dxf",
            "linked.dxf",
            "linked-folder/external.dxf",
            "bad.dxf",
            "other.dwg",
        )
    ):
        xref.attach(doc, block_name=f"X{i}", filename=filename)
    doc.saveas(root / "site.dxf")
    report = project(root)
    assert [e.status for e in report.references] == [
        "outside_root",
        "absolute_path",
        "absolute_path",
        "missing",
        "missing",
        "unreadable",
        "unsupported_format",
    ]
    assert len(report.drawings) == 1
    with pytest.raises(ReviewError, match="outside root"):
        resolve_xrefs(XrefRequest(root=root, host="../external.dxf"))


def test_case_collisions_and_unsafe_zip_members(tmp_path):
    doc = ezdxf.new()
    xref.attach(doc, block_name="Ref", filename="Side.dxf")
    doc.saveas(tmp_path / "site.dxf")
    with ZipFile(tmp_path / "collision.zip", "w") as archive:
        archive.write(tmp_path / "site.dxf", "site.dxf")
        archive.writestr("side.dxf", b"")
        archive.writestr("SIDE.DXF", b"")
    report = read_set(tmp_path / "collision.zip")
    assert report.references[0].status == "ambiguous"
    with ZipFile(tmp_path / "unsafe.zip", "w") as archive:
        archive.writestr("../link.dxf", b"")
    with pytest.raises(ReviewError, match="unsafe"):
        read_set(tmp_path / "unsafe.zip")
    assert not (tmp_path.parent / "link.dxf").exists()


def test_units_applied_once_or_qualified(tmp_path):
    host = ezdxf.new(units=units.MM)
    line = ezdxf.new(units=units.IN)
    line.modelspace().add_line((0, 0), (2, 0))
    line.saveas(tmp_path / "inch.dxf")
    xref.attach(host, block_name="Inches", filename="inch.dxf", scale=25.4)
    xref.attach(host, block_name="Unscaled", filename="inch.dxf")
    wrong = xref.attach(host, block_name="Wrong", filename="inch.dxf", scale=25.4)
    wrong.block().block_record.dxf.units = units.M
    ezdxf.new(units=0).saveas(tmp_path / "unknown.dxf")
    xref.attach(host, block_name="Unknown", filename="unknown.dxf")
    host.saveas(tmp_path / "site.dxf")
    good, missing, mismatch, unknown = project(tmp_path).references
    assert good.expected_unit_scale == pytest.approx(25.4)
    assert endpoints(good, line.modelspace()[0])[1] == pytest.approx((50.8, 0, 0))
    assert missing.status == "scale_conflict" and missing.to_host is None
    assert mismatch.status == "unit_conflict" and unknown.status == "unknown_units"


def test_nested_local_array_and_paper_layout(tmp_path):
    host = ezdxf.new()
    xref.define(host, "Detail", "part.dxf", overlay=True)
    block = host.blocks.new("Grouping", base_point=(3, 4))
    block.add_blockref("Detail", (4, 5))
    host.modelspace().add_blockref(
        "Grouping",
        (50, 100),
        dxfattribs={
            "row_count": 3,
            "column_count": 2,
            "column_spacing": 5,
            "rotation": 90,
        },
    )
    host.layout().add_blockref("Detail", (0, 0))
    host.saveas(tmp_path / "site.dxf")
    part = ezdxf.new()
    part.modelspace().add_line((0, 0), (1, 1))
    xref.define(part, "PaperOnly", "omitted.dxf")
    part.layout().add_blockref("PaperOnly", (0, 0))
    part.saveas(tmp_path / "part.dxf")
    a, b, paper = project(tmp_path).references
    assert a.instance[0].column == 0 and b.instance[0].column == 1
    assert endpoints(a, part.modelspace()[0])[0] == pytest.approx((49, 101, 0))
    assert endpoints(b, part.modelspace()[0])[0] == pytest.approx((49, 106, 0))
    assert paper.host_layout == "Layout1"
    assert all(edge.status == "resolved" for edge in (a, b, paper))
    # The existing single-file comparison must warn about overlay-only flags.
    doc = ezdxf.new()
    xref.attach(doc, block_name="Survey", filename="part.dxf", overlay=True)
    doc.saveas(tmp_path / "overlay.dxf")
    warnings = []
    extract_snapshots(tmp_path / "overlay.dxf", _profile_warnings=warnings)
    assert any("external reference" in w for w in warnings)


def test_expansion_limits_fail_closed(monkeypatch):
    monkeypatch.setattr(xref_graph, "MAX_INSERTS", 2)
    with pytest.raises(ReviewError, match="expansion limit"):
        read_set("repaired.zip")


def test_cli_verifies_originals_and_never_trusts_saved_success(tmp_path, capsys):
    saved = tmp_path / "review.json"
    cli = ["xrefs", "site.dxf", "--archive", str(SETS / "circular.zip")]
    assert main([*cli, "--output", str(saved)]) == 1
    assert "Quantities are incomplete on Model" in capsys.readouterr().out
    assert main([*cli, "--verify", str(saved)]) == 1
    assert (
        main(["xrefs", "site.dxf", "--archive", str(SETS / "repaired.zip"), "--verify", str(saved)])
        == 2
    )
    changed = json.loads(saved.read_bytes())
    changed["coverage"] = "complete"
    saved.write_text(json.dumps(changed))
    assert main([*cli, "--verify", str(saved)]) == 2
    assert "differs" in capsys.readouterr().err
    assert main([*cli, "--output", str(saved)]) == 2
    assert json.loads(saved.read_bytes()) == changed


def test_valid_repeated_child_survives_local_cycle(tmp_path):
    host = ezdxf.new()
    block = host.blocks.new("Loop")
    block.add_blockref("Loop", (0, 0))
    xref.define(host, "Drawing", "source.dxf")
    block.add_blockref("Drawing", (1, 0))
    host.modelspace().add_blockref("Loop", (3, 0))
    host.modelspace().add_blockref("Drawing", (10, 0))
    host.saveas(tmp_path / "site.dxf")
    ezdxf.new().saveas(tmp_path / "source.dxf")
    report = project(tmp_path)
    assert [r.status for r in report.references] == ["local_cycle", "resolved", "resolved"]
    assert report.quantity_gaps == {"Model": (0,)}
    assert report.references[1].to_host[0][-1] == 4
    assert report.references[2].to_host[0][-1] == 10


def test_circular_child_repaired_without_touching_host_or_its_reference(tmp_path, capsys):
    with ZipFile(SETS / "circular.zip") as archive:
        archive.extractall(tmp_path)
    args = ["xrefs", "site.dxf", "--root", str(tmp_path)]
    old = tmp_path / "issued.json"
    assert main([*args, "--output", str(old)]) == 1
    host = (tmp_path / "site.dxf").read_bytes()
    target = tmp_path / "steel/rail.dxf"
    with ZipFile(SETS / "repaired.zip") as archive:
        target.write_bytes(archive.read("steel/rail.dxf"))
    assert main([*args, "--verify", str(old)]) == 2
    assert "differs" in capsys.readouterr().err
    graph = project(tmp_path)
    assert not any(r.status == "cycle" for r in graph.references)
    assert graph.unresolved == 3
    assert (tmp_path / "site.dxf").read_bytes() == host
    assert len([r for r in graph.references if r.target == "steel/rail.dxf"]) == 2


def test_budget_is_applied_before_decompressing_and_publishing(monkeypatch, tmp_path):
    from cad_dxf_agent.core import xref_files

    output = tmp_path / "result.json"
    monkeypatch.setattr(xref_files, "MAX_FILE", 1024)
    assert (
        main(
            ["xrefs", "site.dxf", "--archive", str(SETS / "repaired.zip"), "--output", str(output)]
        )
        == 2
    )
    assert not output.exists()


def test_depth_limit_marks_only_affected_placement(monkeypatch):
    monkeypatch.setattr(xref_graph, "MAX_DEPTH", 2)
    graph = read_set("repaired.zip")
    assert graph.references[1].status == "depth_limit"
    assert graph.references[3].status == "resolved"
    assert graph.quantity_gaps == {"Model": (1,)}
