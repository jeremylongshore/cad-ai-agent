"""Reviewed frame selection and bounded IFC broad phase, including installed CLI replay."""

import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from cad_dxf_agent.bim import federation, inventory_worker
from cad_dxf_agent.bim.federation import IDENTITY, federate
from cad_dxf_agent.bim.inventory import GeometryInventory, Mesh
from cad_dxf_agent.cli.analyze import main

PLANT = Path(__file__).resolve().parents[1] / "fixtures" / "ifc"
REFERENCE = PLANT / "plant-m.ifc"
MOVING = PLANT / "plant-mm.ifc"
EXAMPLES = Path(inventory_worker.__file__).parent / "examples"
MATRIX = ((0, -1, 0, 6), (1, 0, 0, -13), (0, 0, 1, -0.5))
BOX = [[0, 0, 0], [1, 1, 1]]


def model(name, bounds):
    digest = hashlib.sha256(name.encode()).hexdigest()
    elements = []
    geometry = []
    for i, box in enumerate(bounds, 1):
        elements.append(
            {
                "step_id": i,
                "ifc_class": "IfcBeam",
                "name": f"B{i}",
                "source": {"kind": "ifc", "source_sha256": digest, "global_id": f"{i:022}"},
                "placement": None,
                "storey": None,
                "review": [],
                "representations": [],
                "properties": [],
            }
        )
        geometry.append(
            {
                "step_id": i,
                "bounds_m": box,
                "exclusion": None if box else "Missing Body representation",
            }
        )
    return GeometryInventory.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "schema_id": "IFC4",
                "source_sha256": digest,
                "backend_version": "test",
                "project": {"global_id": "1" * 22, "name": "Plant", "ifc_class": "IfcProject"},
                "unit": "m",
                "metres_per_unit": 1,
                "element_count": len(elements),
                "review_count": 0,
                "elements": elements,
                "geometry": geometry,
            }
        )
    )


@pytest.fixture
def sources(monkeypatch):
    items = {REFERENCE: model("a", [BOX]), MOVING: model("b", [BOX])}
    monkeypatch.setattr(federation, "geometry_inventory", lambda path, matrix: items[path])
    return items


def confirmed():
    args = (REFERENCE, MOVING)
    preview = federate(*args, transform=IDENTITY)
    assert preview.status == "review" and preview.alignment_id and preview.candidate_count is None
    assert not preview.candidates
    return federate(*args, transform=IDENTITY, confirmation=preview.alignment_id)


@pytest.mark.parametrize(
    "transform",
    [
        None,
        ((-1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0)),
        ((1, 0.01, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0)),
        ((2, 0, 0, 0), (0, 2, 0, 0), (0, 0, 2, 0)),
        ((1, 0, 0, math.inf), (0, 1, 0, 0), (0, 0, 1, 0)),
    ],
)
def test_ifc_rejects_untrusted_frame_even_with_matching_project_names(sources, transform):
    result = federate(REFERENCE, MOVING, transform=transform, confirmation="untrusted")
    assert result.bounds_frame == "separate local frames"
    assert result.status == "review" and not result.candidates
    assert result.candidate_count is None and result.alignment_id is None


def test_ifc_confirmation_binds_ordered_bytes_matrix_and_bounds(sources):
    key = confirmed().alignment_id
    for a, b, transform in [
        (MOVING, REFERENCE, IDENTITY),
        (REFERENCE, MOVING, MATRIX),
        (REFERENCE, REFERENCE, IDENTITY),
    ]:
        report = federate(a, b, transform=transform, confirmation=key)
        assert not report.alignment_confirmed and not report.candidates
    for changed in [model("new", [BOX]), model("b", [[[0, 0, 0], [1, 1, 2]]])]:
        sources[MOVING] = changed
        report = federate(REFERENCE, MOVING, transform=IDENTITY, confirmation=key)
        assert report.status == "review" and report.candidate_count is None
        assert "differs" in report.reasons[0]


def test_ifc_3d_candidates_include_touch_but_exclude_gap_and_never_confirm_a_clash(sources):
    touch = [[0, 0, 1], [1, 1, 3]]
    gap = [[0, 0, 1.001], [1, 1, 3]]
    sources[MOVING] = model("b", [gap, touch, BOX])
    result = confirmed()
    assert result.status == "complete" and result.candidate_count == 2
    assert [int(pair.moving.global_id) for pair in result.candidates] == [2, 3]
    assert result.solid_intersections_evaluated is False
    sources[MOVING] = model("b", [gap])
    assert confirmed().candidate_count == 0


def test_ifc_incomplete_coverage_never_claims_zero_or_a_full_total(sources):
    for bounds in [[], [None], [None, BOX]]:
        sources[MOVING] = model("b", bounds)
        result = confirmed()
        assert result.alignment_confirmed and result.status == "review"
        assert result.candidate_count is None
        assert result.moving.bounded == len(result.candidates) == int(BOX in bounds)
        if bounds:
            assert result.moving.elements[0].exclusion == "Missing Body representation"


def test_ifc_over_budget_withholds_truncated_pairs(sources, monkeypatch):
    monkeypatch.setattr(federation, "MAX_CANDIDATES", 1)
    assert confirmed().candidate_count == 1
    sources[REFERENCE] = model("a", [BOX, BOX])
    result = confirmed()
    assert result.candidate_count is None and not result.candidates
    assert "Narrow" in result.reasons[0]


def test_ifc_mesh_evidence_cannot_omit_or_reassign_elements():
    result = model("a", [BOX])
    for geometry in [[], [{"step_id": 2, "bounds_m": BOX, "exclusion": None}]]:
        with pytest.raises(ValidationError, match="coverage"):
            GeometryInventory.model_validate_json(
                json.dumps(
                    {
                        **result.model_dump(mode="json"),
                        "geometry": geometry,
                    }
                )
            )
    for box, reason in [(BOX, "excluded"), (None, None), (BOX[::-1], None)]:
        with pytest.raises(ValidationError):
            Mesh.model_validate_json(
                json.dumps({"step_id": 1, "bounds_m": box, "exclusion": reason})
            )


def test_ifc_federation_missing_backend(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("cad_dxf_agent.bim.inventory.find_spec", lambda _: None)
    output = tmp_path / "denied.json"
    assert main(["ifc-federate", str(REFERENCE), str(MOVING), "--output", str(output)]) == 2
    assert "cad-dxf-agent[bim]" in capsys.readouterr().err
    assert not output.exists()


@pytest.fixture
def native():
    pytest.importorskip("ifcopenshell")
    return inventory_worker.read_inventory


def test_ifc_native_exclusions_and_vertex_budget(native, monkeypatch):
    data = REFERENCE.read_bytes()
    missing = native(data.replace(b"#33,#37", b"$,$"), transform=IDENTITY)
    assert missing["geometry"][1]["exclusion"] == "Unavailable project placement"
    missing = native(data.replace(b"#33,#37", b"#33,$"), transform=IDENTITY)
    assert missing["geometry"][1]["exclusion"] == "Missing Body representation"
    monkeypatch.setattr(inventory_worker, "MAX_VERTICES", 1)
    limited = native(data, transform=IDENTITY)
    assert all("budget" in row["exclusion"] for row in limited["geometry"])


def test_ifc_rotates_actual_vertices_before_taking_bounds(native):
    data = REFERENCE.read_bytes().replace(
        b"IFCRECTANGLEPROFILEDEF(.AREA.,$,#20,4.0,0.4)",
        b"IFCCIRCLEPROFILEDEF(.AREA.,$,#20,1.0)",
    )
    c = math.sqrt(0.5)
    matrix = ((c, -c, 0, 0), (c, c, 0, 0), (0, 0, 1, 0))
    low, high = native(data, transform=matrix)["geometry"][0]["bounds_m"]
    # A rotated axis-aligned box would have width 2*sqrt(2).
    assert high[0] - low[0] == pytest.approx(2, abs=0.003)


def test_ifc_installed_alignment_and_replay(native, tmp_path):
    def run(*args, expected=0):
        result = subprocess.run(
            [sys.executable, "-I", "-m", "cad_dxf_agent.cli.analyze", "ifc-federate", *args],
            cwd=tmp_path,
            capture_output=True,
            timeout=150,
        )
        assert result.returncode == expected, result.stderr
        if expected:
            assert result.stderr and not result.stdout
        return result.stdout

    inputs = (REFERENCE, MOVING, "--matrix", *(str(n) for row in MATRIX for n in row))
    before = [p.read_bytes() for p in inputs[:2]]
    preview = json.loads(run(*inputs))
    assert preview["status"] == "review" and preview["candidates"] == []
    assert preview["alignment_id"] and not preview["alignment_confirmed"]
    dest = tmp_path / "reviewed boxes.json"
    request = (*inputs, "--confirm-alignment", preview["alignment_id"], "--output", dest)
    assert not run(*request)
    saved = dest.read_bytes()
    report = json.loads(saved)
    assert report["status"] == "complete" and report["candidate_count"] == 1
    assert not report["solid_intersections_evaluated"]
    (pair,) = report["candidates"]
    beam = report["reference"]["elements"][0]
    duct = report["moving"]["elements"][1]
    assert pair == {"reference": beam["source"], "moving": duct["source"]}
    assert beam["name"] == "Beam B1" and duct["name"] == "Supply D1"
    assert duct["bounds_m"][0] == pytest.approx([8.9, -3, 4.5])
    assert duct["bounds_m"][1] == pytest.approx([9.1, -1, 4.7])
    assert [p.read_bytes() for p in inputs[:2]] == before
    run(*request, expected=2)
    assert dest.read_bytes() == saved


def test_ifc_shared_frame_does_not_decide_known_penetration(native):
    for name, count in [("duct", 1), ("clear", 0)]:
        args = (EXAMPLES / "beam.ifc", EXAMPLES / f"{name}.ifc")
        preview = federate(*args, transform=IDENTITY)
        result = federate(*args, transform=IDENTITY, confirmation=preview.alignment_id)
        assert result.candidate_count == count
        assert not result.solid_intersections_evaluated
