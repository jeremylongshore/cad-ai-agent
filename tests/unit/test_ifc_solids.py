"""Analytic cases and installed IFC4 solid checks. Native dependencies are optional."""

import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from cad_dxf_agent.bim import inventory_worker, solids
from cad_dxf_agent.bim.federation import IDENTITY
from cad_dxf_agent.bim.inventory import Locator
from cad_dxf_agent.bim.solids import Measurement, Policy, _Pair, classify, pair_key
from cad_dxf_agent.cli.analyze import main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ifc"
SAMPLES = Path(inventory_worker.__file__).parent / "examples"
BEAM = SAMPLES / "beam.ifc"
DUCT = SAMPLES / "duct.ifc"
A = Locator(kind="ifc", source_sha256="a" * 64, global_id="0DKNG2EHHHRhOaVweGCaz4")
B = Locator(kind="ifc", source_sha256="b" * 64, global_id="1lOdSV$qTRnwzsqMCpS5W8")


@pytest.fixture
def kernel():
    pytest.importorskip("OCP")
    pytest.importorskip("ifcopenshell")
    from cad_dxf_agent.bim import solid_worker

    return solid_worker


def pair(evidence):
    return _Pair(left=A.global_id, right=B.global_id, evidence=evidence)


def test_ifc_pair_identity_deduplication_and_unavailable_geometry():
    assert pair_key(A, B) == pair_key(B, A)
    assert pair_key(A, B) != pair_key(A, B.model_copy(update={"source_sha256": "c" * 64}))
    parts = [{A.global_id: "IfcBeam"}, {B.global_id: "IfcDuctSegment"}]
    box = (0, 0, 0, 1, 1, 1)
    bounds = ({A.global_id: box}, {B.global_id: box})
    reply = SimpleNamespace(excluded=((), ()), bounds=bounds, tested=[])
    with pytest.raises(ValueError, match="omitted"):
        solids._resolve(reply, (A, B), parts, Policy())
    reply.tested = [pair(None), pair(None)]
    _, rows = solids._resolve(reply, (A, B), parts, Policy())
    assert len(rows) == 1 and rows[0].kind == "review" and rows[0].violation is None
    reply.excluded = ((), (B.global_id,))
    with pytest.raises(ValueError, match="bounds"):
        solids._resolve(reply, (A, B), parts, Policy())


@pytest.mark.parametrize(
    "gap,clearance,touch,kind,violation",
    [
        (0, 0, "flag", "touch", True),
        (0, 0, "allow", "touch", False),
        (0, 0.05, "allow", "touch", True),
        (1e-6, 0, "allow", "touch", False),
        (1.1e-6, 0, "flag", "separated", False),
        (0.04999, 0.05, "flag", "clearance", True),
        (0.05, 0.05, "flag", "separated", False),
    ],
)
def test_ifc_contact_policy(gap, clearance, touch, kind, violation):
    policy = Policy(clearance_m=clearance, touch_policy=touch)
    evidence = Measurement(
        gap_m=gap, common_m3=0, contained=None, witnesses_m=((0, 0, 0), (0, 0, gap))
    )
    result = classify(pair(evidence), A, B, policy)
    assert (result.kind, result.violation) == (kind, violation)


def test_ifc_invalid_measurements_and_policy():
    for change in [
        {"clearance_m": -1},
        {"contact_m": 0},
        {"clearance_m": math.inf},
        {"classes": ("Beam", "IfcDuctSegment")},
        {"touch_policy": "silent"},
    ]:
        with pytest.raises(ValidationError):
            Policy(**change)
    for change in [{"gap_m": 0.1}, {"contained": "both"}, {"common_m3": -1}]:
        raw = dict(gap_m=0, common_m3=0, contained=None, witnesses_m=((0, 0, 0), (0, 0, 0)))
        with pytest.raises(ValidationError):
            Measurement(**{**raw, **change})


def test_ifc_stale_source_stops_before_native_check(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("stale snapshot reached worker")

    monkeypatch.setattr(subprocess, "run", forbidden)
    with pytest.raises(ValueError, match="changed after alignment"):
        solids._run((BEAM, DUCT), (A, B), ({}, {}), IDENTITY, Policy())


@pytest.mark.parametrize("failure", ["crash", "timeout", "malformed", "wrong source"])
def test_ifc_solid_worker_failures_do_not_publish(monkeypatch, failure):
    def invoke(*args, **kwargs):
        if failure == "crash":
            raise subprocess.CalledProcessError(3, ["worker"], stderr=b"private")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(["worker"], 90)
        if failure == "malformed":
            return SimpleNamespace(stdout=b"private")
        return SimpleNamespace(
            stdout=json.dumps(
                {
                    "hashes": ["a" * 64, "b" * 64],
                    "backend": "test",
                    "bounds": [{}, {}],
                    "tested": [],
                    "excluded": [[], []],
                }
            ).encode()
        )

    monkeypatch.setattr(subprocess, "run", invoke)
    models = [
        SimpleNamespace(source_sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        for p in (BEAM, DUCT)
    ]
    with pytest.raises(ValueError) as error:
        solids._run((BEAM, DUCT), models, ({}, {}), IDENTITY, Policy())
    assert "private" not in str(error.value)


def test_ifc_solid_optional_extra(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(solids, "find_spec", lambda name: None)
    target = tmp_path / "denied.json"
    assert main(["ifc-clashes", str(BEAM), str(DUCT), "--output", str(target)]) == 2
    assert "cad-dxf-agent[bim-solids]" in capsys.readouterr().err
    assert not target.exists()


def test_ifc_solid_bounds_include_the_native_gap_in_xyz_order(kernel):
    box = kernel.Bnd_Box()
    with pytest.raises(ValueError, match="Invalid solid bounds"):
        kernel.solid_bounds(box)
    box.Update(-3, -2, -1, 4, 5, 6)
    box.SetGap(0.125)
    assert kernel.solid_bounds(box) == (-3.125, -2.125, -1.125, 4.125, 5.125, 6.125)
    box.OpenZmax()
    with pytest.raises(ValueError, match="Invalid solid bounds"):
        kernel.solid_bounds(box)


def test_ifc_nonfinite_solid_corner_cannot_enter_spatial_index(kernel):
    box = kernel.Bnd_Box()
    box.Update(0, 0, 0, 1, 2, 3)
    box.SetGap(math.nan)
    with pytest.raises(ValueError, match="Invalid solid bounds"):
        kernel.solid_bounds(box)


def test_ifc_analytic_solids_precision_and_recall(kernel):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    def box(x, size=1):
        return BRepPrimAPI_MakeBox(gp_Pnt(x, 0, 0), size, size, size).Shape()

    def cylinder(x, y):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, 0), gp_Dir(0, 0, 1)), 0.5, 1).Shape()

    unit = box(0)
    inside = BRepPrimAPI_MakeBox(gp_Pnt(0.2, 0.2, 0.2), 0.2, 0.2, 0.2).Shape()
    # With a 50 mm separation requirement. The cylinders' boxes overlap in all axes.
    cases = [
        (unit, box(0.5), "penetration", 0.5, 0, True),
        (unit, inside, "containment", 0.008, 0, True),
        (inside, unit, "containment", 0.008, 0, True),
        (unit, unit, "coincident", 1, 0, True),
        (unit, box(1), "touch", 0, 0, True),
        (unit, box(1.02), "clearance", 0, 0.02, True),
        (unit, box(1.05), "separated", 0, 0.05, False),
        (unit, box(1.3), "separated", 0, 0.3, False),
        (cylinder(0, 0), cylinder(0.8, 0.8), "separated", 0, math.hypot(0.8, 0.8) - 1, False),
    ]
    truth, reported = set(), set()
    for i, (a, b, kind, volume, gap, expected) in enumerate(cases):
        evidence = Measurement.model_validate(kernel.measure(a, b))
        result = classify(pair(evidence), A, B, Policy(clearance_m=0.05))
        assert result.kind == kind
        assert evidence.common_m3 == pytest.approx(volume)
        assert evidence.gap_m == pytest.approx(gap)
        if expected:
            truth.add(i)
        if result.violation:
            reported.add(i)
    assert len(truth & reported) / len(reported) == 1
    assert len(truth & reported) / len(truth) == 1
    assert len(reported) == 6


def load(kernel, path, source):
    raw = path.read_bytes()
    bodies, missing = kernel.load(
        raw, {"sha256": hashlib.sha256(raw).hexdigest(), "ids": [source.global_id]}, None
    )
    assert not missing
    return bodies


def test_ifc_opening_is_subtracted_and_clearance_expands_native_bounds(kernel, monkeypatch):
    beam = load(kernel, BEAM, A)
    duct = load(kernel, DUCT, B)
    raised = load(kernel, SAMPLES / "clear.ifc", B)
    sleeve = load(kernel, FIXTURES / "sleeved-beam.ifc", A)
    assert kernel.evaluate(beam, duct, 0, None)[0]["evidence"]["common_m3"] == pytest.approx(0.016)
    assert kernel.evaluate(beam, raised, 0.15, None) == []
    gap = kernel.evaluate(beam, raised, 0.25, None)[0]["evidence"]
    assert gap["gap_m"] == pytest.approx(0.2) and gap["common_m3"] == 0
    hole = kernel.evaluate(sleeve, duct, 0.0, None)[0]["evidence"]
    assert hole["gap_m"] == pytest.approx(0.05) and hole["common_m3"] == 0
    monkeypatch.setattr(kernel, "MAX_PAIRS", 0)
    assert kernel.evaluate(beam, duct, 0, None) is None


def test_ifc_unexpected_mesh_is_excluded_without_reading_solid_bytes(kernel, monkeypatch):
    # The default iterator returns a triangulation with a valid product identity.
    create_shape = kernel.geom.create_shape
    monkeypatch.setattr(
        kernel.geom,
        "create_shape",
        lambda settings, element: create_shape(kernel.geom.settings(), element),
    )
    data = BEAM.read_bytes()
    request = {"sha256": hashlib.sha256(data).hexdigest(), "ids": [A.global_id]}
    assert kernel.load(data, request, None) == ({}, [A.global_id])


def test_ifc_rejects_non_solid_shape(kernel):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.gp import gp_Pnt

    edge = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0), gp_Pnt(1, 0, 0)).Shape()
    with pytest.raises(ValueError, match="non-solid"):
        kernel.solid_union(edge)


def test_ifc_solid_cli_installed_mixed_units(kernel, tmp_path):
    fixed, moving = (FIXTURES / name for name in ("plant-m.ifc", "plant-mm.ifc"))
    before = [p.read_bytes() for p in (fixed, moving)]
    matrix = ["0", "-1", "0", "6", "1", "0", "0", "-13", "0", "0", "1", "-0.5"]
    args = [
        sys.executable,
        "-I",
        "-m",
        "cad_dxf_agent.cli.analyze",
        "ifc-clashes",
        fixed,
        moving,
        "--matrix",
        *matrix,
        "--classes",
        "IfcDuctSegment",
        "IfcBeam",
    ]

    def run(*extra):
        return subprocess.run(
            [*args, *extra], cwd=tmp_path, check=True, capture_output=True, timeout=240
        ).stdout

    preview = json.loads(run())
    assert preview["status"] == "review" and preview["violation_count"] is None
    assert preview["results"] == []
    dest = tmp_path / "checked solids.json"
    assert not run("--confirm-alignment", preview["alignment_id"], "--output", dest)
    report = json.loads(dest.read_bytes())
    assert report["status"] == "complete" and report["alignment_confirmed"]
    assert report["filtered_pairs"] == 2 and report["eligible_pairs"] == 2
    assert report["violation_count"] == report["pruned_pairs"] == 1
    (finding,) = report["results"]
    assert finding["kind"] == "containment" and finding["evidence"]["contained"] == "moving"
    assert finding["evidence"]["common_m3"] == pytest.approx(0.08)
    assert [p.read_bytes() for p in (fixed, moving)] == before


def test_ifc_missing_body_withholds_total_and_preserves_exclusion(monkeypatch):
    from cad_dxf_agent.bim.federation import Envelope, Model
    from cad_dxf_agent.bim.inventory import Identity

    def model(source, available):
        item = Envelope(
            source=source,
            ifc_class="IfcBeam",
            name="B1",
            bounds_m=((0, 0, 0), (1, 1, 1)) if available else None,
            exclusion=None if available else "Missing Body representation",
        )
        return Model(
            source_sha256=source.source_sha256,
            project=Identity(global_id="0" * 22, name=None, ifc_class="IfcProject"),
            unit="m",
            backend_version="test",
            elements=(item,),
            eligible=1,
            bounded=int(available),
        )

    frame = SimpleNamespace(
        reference=model(A, True),
        moving=model(B, False),
        alignment_id="d" * 64,
        alignment_confirmed=True,
        moving_to_reference_m=IDENTITY,
    )
    report = solids._evaluate((BEAM, DUCT), frame, Policy())
    assert report.status == "review" and report.violation_count is None and not report.results
    assert report.exclusions[0].source == B
    assert report.exclusions[0].reason == "Missing Body representation"
    frame.moving = model(B, True)
    monkeypatch.setattr(
        solids,
        "_run",
        lambda *args: SimpleNamespace(
            backend="test",
            bounds=({A.global_id: (0, 0, 0, 1, 1, 1)}, {}),
            excluded=((), (B.global_id,)),
            tested=[],
        ),
    )
    report = solids._evaluate((BEAM, DUCT), frame, Policy())
    assert report.status == "review" and report.violation_count is None
    assert "closed solid" in report.exclusions[0].reason
