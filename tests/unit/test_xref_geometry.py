"""Real host/child coordinates, linear quantities and revision identity."""

import hashlib
import math
from pathlib import Path
from zipfile import ZipFile

import ezdxf
import pytest
from ezdxf import units, xref

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core import xref_geometry
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.xref_geometry import GeometryRequest, review_geometry
from cad_dxf_agent.core.xref_graph import XrefRequest

SETS = Path(__file__).parents[1] / "fixtures/revision/xrefs"


def source(path, **kwargs):
    return XrefRequest(
        host="site.dxf", **({"root": path} if path.is_dir() else {"archive": path}), **kwargs
    )


def review(before, after=None):
    return review_geometry(
        GeometryRequest(original=source(before), revision=source(after) if after else None)
    )


def doc(unit=units.MM):
    return ezdxf.new("R2018", units=unit)


def test_child_only_revision_measures_both_placements_and_preserves_lock(tmp_path):
    original, revised = SETS / "repaired.zip", SETS / "extended.zip"
    r = review(original, revised)
    assert r.complete and r.changed_sources == ("steel/rail.dxf",)
    first, direct, survey = r.original.layouts[0].paths
    assert first.points == ((90, 206, 0), (90, 198, 0))
    assert direct.points == ((15, 18, 0), (19, 18, 0))
    assert first.source.source_sha256 == direct.source.source_sha256
    assert first.source.handle == direct.source.handle
    assert first.source.instance_path != direct.source.instance_path
    assert r.original.layouts[0].layer_lengths == {"0": 12, "Survey": math.sqrt(800)}
    a, b, c = r.revision.layouts[0].paths
    assert a.points[-1] == (90, 194, 0) and b.points[-1] == (21, 18, 0)
    assert c == survey
    changes = r.changes[0]
    assert changes.length_delta == 6
    assert [(v.status, v.before, v.after) for v in changes.paths] == [
        ("modified", 0, 0),
        ("modified", 1, 1),
    ]
    folders = []
    for path, scene in [(original, r.original), (revised, r.revision)]:
        folder = tmp_path / path.stem
        folders.append(folder)
        with ZipFile(path) as bundle:
            bundle.extractall(folder)
        for drawing in scene.links.drawings:
            assert (
                hashlib.sha256((folder / drawing.path).read_bytes()).hexdigest() == drawing.sha256
            )
        assert ezdxf.readfile(folder / survey.owner).layers.get("Survey").is_locked()
    assert review(*folders) == r


def test_missing_is_not_a_deletion_and_only_affected_layout_is_partial(tmp_path):
    archive = SETS / "repaired.zip"
    with ZipFile(archive) as files:
        files.extractall(tmp_path)
    (tmp_path / "steel/rail.dxf").unlink()
    report = review(archive, tmp_path)
    assert not report.complete
    model, paper = report.revision.layouts
    assert not model.complete and paper.complete
    assert model.measured_length == math.sqrt(800)
    assert report.changes[0].length_delta is None
    assert [p.status for p in report.changes[0].paths] == ["unverified", "unverified"]
    assert report.changes[1].length_delta == 0
    circular = review(SETS / "circular.zip")
    assert not circular.complete and circular.original.layouts[0].layer_lengths["0"] == 12


def test_diamond_arrays_and_native_unit_conversion(tmp_path):
    host = doc()
    host.modelspace().add_line((0, 0, 0), (0, 0, 3))
    for name, offset in [("a", 0), ("b", 100)]:
        xref.attach(host, block_name=name, filename=f"{name}.dxf", insert=(offset, 0))
        branch = doc()
        xref.define(branch, "Shared", "child.dxf")
        local = branch.blocks.new("local")
        local.add_blockref("Shared", (0, 0)).set_scale(25.4)
        array = branch.modelspace().add_blockref("local", (2, 0))
        array.grid((1, 2), (0, 40))
        branch.saveas(tmp_path / f"{name}.dxf")
    host.saveas(tmp_path / "site.dxf")
    child = doc(units.IN)
    child.modelspace().add_line((0, 0), (1, 0))
    child.saveas(tmp_path / "child.dxf")
    r = review(tmp_path)
    model = r.original.layouts[0]
    assert r.complete and r.original.links.resolved == 6
    assert len(model.paths) == 5
    assert model.measured_length == pytest.approx(3 + 4 * 25.4)
    assert [p.points[0][0] for p in model.paths[1:]] == [2, 42, 102, 142]
    assert len({p.source.instance_path for p in model.paths}) == 5


def test_transformed_curves_use_native_lengths_and_keep_bulge_direction(tmp_path):
    host = doc()
    child = doc()
    xref.attach(host, block_name="Pipe", filename="child.dxf", scale=2, rotation=90)
    host.saveas(tmp_path / "site.dxf")
    model = child.modelspace()
    model.add_arc((0, 0), 3, 0, 90)
    model.add_circle((0, 0), 2)
    model.add_lwpolyline([(0, 0, -1), (2, 0, 0), (3, 0, 0)], format="xyb")
    model.add_polyline3d([(0, 0, 0), (3, 4, 0), (3, 4, 2)])
    model.add_ellipse((0, 0), major_axis=(2, 0), ratio=0.5)
    model.add_open_spline([(0, 0), (0, 1), (1, 1), (1, 0)])
    child.saveas(tmp_path / "child.dxf")
    report = review(tmp_path)
    assert report.complete
    paths = report.original.layouts[0].paths
    assert [p.length for p in paths] == pytest.approx(
        [3 * math.pi, 8 * math.pi, 2 * (math.pi + 1), 14, 19.37689644, 4]
    )
    assert paths[2].points[0] == pytest.approx((0, 0, 0))
    assert paths[2].points[-1] == pytest.approx((0, 6, 0))


def test_moved_and_removed_paths_are_distinct_from_unsupported_geometry(tmp_path):
    old = SETS / "repaired.zip"
    with ZipFile(old) as bundle:
        bundle.extractall(tmp_path)
    site = tmp_path / "site.dxf"
    host = ezdxf.readfile(site)
    frame, rail, survey = host.modelspace().query("INSERT")
    frame.dxf.insert = (50, 100)
    host.modelspace().delete_entity(rail)
    host.modelspace().add_line((0, 0), (4, 0))
    host.saveas(site)
    report = review(old, tmp_path)
    assert report.complete and report.changes[0].length_delta == 0
    assert [p.status for p in report.changes[0].paths] == ["modified", "removed", "added"]
    host.modelspace().add_spline([(1, 1), (2, 3), (4, 4)])
    host.saveas(site)
    partial = review(old, tmp_path)
    assert not partial.complete and partial.changes[0].length_delta is None
    assert partial.revision.layouts[0].paths[1].exception


def test_replay_limits_and_unknown_units(tmp_path, monkeypatch):
    host = doc(0)
    host.modelspace().add_line((0, 0), (5, 3))
    host.saveas(tmp_path / "site.dxf")
    assert not review(tmp_path).complete
    with pytest.raises(ReviewError, match="matching host"):
        review(tmp_path, SETS / "extended.zip")
    monkeypatch.setattr(xref_geometry, "MAX_POINTS", 1)
    with pytest.raises(ReviewError, match="vertices"):
        review(tmp_path)


def test_cli_replay_and_wrong_revision_do_not_publish(tmp_path, capsys):
    saved = tmp_path / "paths.json"
    args = ["xrefs", "site.dxf", "--archive", str(SETS / "repaired.zip")]
    compare = ["--compare-archive", str(SETS / "extended.zip")]
    assert main([*args, *compare, "--output", str(saved)]) == 0
    assert "length change +6" in capsys.readouterr().out
    assert main([*args, *compare, "--verify", str(saved)]) == 0
    wrong = tmp_path / "wrong.json"
    assert main([*args, "--geometry", "--verify", str(saved), "--output", str(wrong)]) == 2
    assert not wrong.exists()
    assert main([*args, "--compare-archive", str(SETS / "circular.zip")]) == 1
    assert "withheld" in capsys.readouterr().out
