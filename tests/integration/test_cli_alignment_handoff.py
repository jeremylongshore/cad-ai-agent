"""Replay manual points across review, application, and delivery of actual DXFs."""

import hashlib
import json

import ezdxf
import pytest
from ezdxf import units

from cad_dxf_agent.cli.main import main


@pytest.fixture
def drawings(tmp_path):
    master = tmp_path / "master-in.dxf"
    revision = tmp_path / "revision-mm.dxf"
    for path, unit, scale, offset in [(master, units.IN, 1, 0), (revision, units.MM, 25.4, 2)]:
        doc = ezdxf.new(units=unit)
        for y in [0, 10, 20]:
            doc.modelspace().add_line(
                (offset * scale, y * scale), ((10 + offset) * scale, y * scale)
            )
        doc.saveas(path)
    return master, revision


POINTS = ["--control-points=-10,0:-203.2,0", "--control-points", "10,0:304.8,0"]


def test_reviewed_change_is_delivered_in_master_units(drawings, tmp_path, capsys):
    master, revision = drawings
    doc = ezdxf.readfile(revision)
    doc.modelspace().add_circle((42 * 25.4, 20 * 25.4), 3 * 25.4)
    doc.saveas(revision)
    sources = [str(master), str(revision)]
    summary = dict(added=1, removed=0, modified=0, moved=0, unchanged=3)
    for command in ["diff", "compare", "explain", "dry-run"]:
        assert main(["--json", command, *sources, *POINTS]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["summary"] == summary
        if command == "dry-run":
            assert [op["op_type"] for op in result["ops"]] == ["add"]

    output, bundle = tmp_path / "issued.dxf", tmp_path / "packet"
    assert main(["apply", *sources, *POINTS, "--output", str(output), "--approve-all"]) == 1
    assert main(["bundle", *sources, *POINTS, "--output-dir", str(bundle), "--approve-all"]) == 1
    receipt = json.loads((bundle / "run_metadata.json").read_text())
    config = receipt["comparison_config"]
    assert config["alignment"]["control_points"] == [[[-10, 0], [-203.2, 0]], [[10, 0], [304.8, 0]]]
    assert config["alignment"]["control_point_units"] == "native"
    assert config["tolerance"] == 1.0
    assert receipt["ops_count"] == receipt["success_count"] == 1
    delivery = bundle / receipt["output_drawing"]["filename"]
    assert receipt["output_drawing"]["sha256"] == hashlib.sha256(delivery.read_bytes()).hexdigest()
    for path in [output, delivery]:
        doc = ezdxf.readfile(path)
        assert doc.units == units.IN
        lines = doc.modelspace().query("LINE")
        for line, original in zip(
            lines, ezdxf.readfile(master).modelspace().query("LINE"), strict=True
        ):
            assert line.dxf.start == original.dxf.start
            assert line.dxf.end == original.dxf.end
        (circle,) = doc.modelspace().query("CIRCLE")
        assert tuple(circle.dxf.center) == pytest.approx((40, 20, 0))
        assert circle.dxf.radius == pytest.approx(3)


def test_handoff_keeps_reviewed_tolerance(drawings, tmp_path, capsys):
    master, revision = drawings
    doc = ezdxf.readfile(revision)
    doc.modelspace().query("LINE")[0].dxf.end = (12.6 * 25.4, 0, 0)
    doc.saveas(revision)
    for tolerance, changes in [([], 0), (["--tolerance", "0.25"], 1)]:
        options = [str(master), str(revision), *POINTS, *tolerance]
        for command in ["diff", "dry-run", "explain"]:
            assert main(["--json", command, *options]) == changes
            assert json.loads(capsys.readouterr().out)["summary"]["modified"] == changes
        out = tmp_path / "output.dxf"
        assert main(["apply", *options, "--approve-all", "--output", str(out)]) == changes
        assert out.exists() == bool(changes)
        capsys.readouterr()


@pytest.mark.parametrize(
    "command", ["align", "diff", "compare", "dry-run", "explain", "apply", "bundle"]
)
def test_rejected_pairs_preserve_issued_files(command, drawings, tmp_path, capsys):
    master, revision = drawings
    out = tmp_path / "delivery"
    out.mkdir()
    issued = out / "diff_overlay.dxf"
    issued.write_bytes(master.read_bytes())
    dest = []
    if command == "apply":
        dest = ["--approve-all", "--output", str(issued)]
    elif command in {"diff", "compare", "dry-run", "bundle"}:
        dest = ["--output-dir", str(out)]
    args = [command, str(master), str(revision), *dest, "--control-points"]
    assert main([*args, "0,0:50.8,0", "10,0:50.8,0"]) == 2
    assert "same revision point" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    assert list(out.iterdir()) == [issued]
    assert issued.read_bytes() == master.read_bytes()


@pytest.mark.parametrize("new_circle", [True, False])
def test_rotated_revision_preserves_the_native_circle_plane(tmp_path, new_circle):
    from math import pi

    from ezdxf.math import OCS, Matrix44, Vec3

    master, revision, issued = [tmp_path / name for name in ("m.dxf", "r.dxf", "issued.dxf")]
    doc = ezdxf.new(units=units.IN)
    doc.modelspace().add_line((0, 0), (10, 0))
    if not new_circle:
        doc.modelspace().add_circle((3, 5, 2), 1)
    doc.saveas(master)
    if not new_circle:
        doc.modelspace().delete_entity(doc.modelspace().query("CIRCLE").first)
    normal = Vec3(1, 2, 3).normalize()
    center = (3, 5, 2)
    doc.modelspace().add_circle(
        OCS(normal).from_wcs(center), 2.5, dxfattribs={"extrusion": normal, "thickness": -0.5}
    )
    transform = Matrix44.z_rotate(pi / 2) @ Matrix44.translate(2, 0, 0) @ Matrix44.scale(25.4)
    for entity in doc.modelspace():
        entity.transform(transform)
    doc.units = units.MM
    doc.saveas(revision)
    assert (
        main(
            [
                "apply",
                str(master),
                str(revision),
                "--output",
                str(issued),
                "--approve-all",
                "--control-points",
                "0,0:50.8,0",
                "10,0:50.8,254",
            ]
        )
        == 1
    )
    (circle,) = ezdxf.readfile(issued).modelspace().query("CIRCLE")
    assert tuple(circle.ocs().to_wcs(circle.dxf.center)) == pytest.approx(center)
    assert tuple(circle.dxf.extrusion) == pytest.approx(tuple(normal))
    assert circle.dxf.radius == pytest.approx(2.5)
    assert circle.dxf.thickness == pytest.approx(-0.5)


@pytest.mark.parametrize("tolerance", ["nan", "inf", "-1"])
def test_invalid_tolerance_preserves_delivery(drawings, tmp_path, capsys, tolerance):
    master, revision = drawings
    output = tmp_path / "delivered.dxf"
    output.write_bytes(master.read_bytes())
    assert (
        main(
            [
                "apply",
                str(master),
                str(revision),
                *POINTS,
                "--tolerance",
                tolerance,
                "--output",
                str(output),
                "--approve-all",
            ]
        )
        == 2
    )
    assert "--tolerance requires a finite, nonnegative number" in capsys.readouterr().err
    assert output.read_bytes() == master.read_bytes()
