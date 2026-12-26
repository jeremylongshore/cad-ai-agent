"""Source identity, completeness and fail-closed replay for coordination evidence."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from cad_dxf_agent.models.coordination import CoordinationResult, DxfSource, IfcSource, PdfSource


def digest(name):
    return hashlib.sha256(name.encode()).hexdigest()


def dxf(column):
    return {
        "kind": "dxf",
        "source_sha256": digest("child.dxf"),
        "layout": "Model",
        "handle": "2f",
        "instance_path": [
            {"parent_sha256": digest("host.dxf"), "handle": "1A", "row": 0, "column": column},
            {"parent_sha256": digest("floor.dxf"), "handle": "F4"},
        ],
    }


def ifc(revision):
    return {
        "kind": "ifc",
        "source_sha256": digest(revision),
        "global_id": "1lOdSV$qTRnwzsqMCpS5W8",
    }


@pytest.fixture
def payload():
    return {
        "schema_version": 1,
        "operation": "count",
        "policy": {"name": "physical instances", "version": "1", "tolerance": 0},
        "scope": {"layouts": ["Model"], "levels": ["Ground"]},
        "coverage": {"eligible": 2, "evaluated": 2},
        "sources": [dxf(0), dxf(1)],
        "status": "complete",
        "value": 2,
        "unit": "count",
        "evidence": [
            {"source_index": 0, "description": "west"},
            {"source_index": 1, "description": "east"},
        ],
    }


def test_nested_insert_path_preserves_cell_and_all_source_revisions(payload):
    result = CoordinationResult.model_validate(payload)
    assert result == CoordinationResult.model_validate_json(result.model_dump_json())
    first, second = result.sources
    assert isinstance(first, DxfSource) and isinstance(second, DxfSource)
    assert first != second and first.handle == second.handle == "2F"
    assert [step.handle for step in first.instance_path] == ["1A", "F4"]
    assert second.instance_path[0].column == 1
    revisions = {digest(f"{name}.dxf") for name in ("host", "floor", "child")}
    result.verify_sources(revisions)
    for missing in revisions:
        with pytest.raises(ValueError, match="source revisions"):
            result.verify_sources(revisions - {missing})


def test_ifc_identity_requires_both_model_and_global_id(payload):
    payload["sources"] = [ifc("duct"), ifc("raised")]
    result = CoordinationResult.model_validate_json(json.dumps(payload))
    assert isinstance(result.sources[0], IfcSource)
    assert result.sources[0] != result.sources[1]
    assert result == CoordinationResult.model_validate_json(result.model_dump_json())
    result.verify_sources({digest("duct"), digest("raised")})
    with pytest.raises(ValueError, match="source revisions"):
        result.verify_sources({digest("duct")})
    with pytest.raises(ValidationError):
        IfcSource.model_validate({**ifc("duct"), "global_id": "9" * 22})


def test_pdf_crop_rotation_and_calibration_round_trip():
    source = dict(
        kind="pdf",
        source_sha256=digest("a"),
        page=2,
        crop=[-4, 20, 60, 200],
        rotation=270,
        calibration_sha256=digest("b"),
    )
    locator = PdfSource.model_validate(source)
    assert PdfSource.model_validate_json(locator.model_dump_json()) == locator
    for changed in [{"page": 0}, {"rotation": False}, {"crop": [1, 0, 1, 5]}, {"rotation": 45}]:
        with pytest.raises(ValidationError):
            PdfSource.model_validate({**source, **changed})


@pytest.mark.parametrize(
    "change",
    [
        {"sources": [dxf(0), dxf(0)]},
        {"schema_version": 2},
        {"schema_version": True},
        {"unit": "units"},
        {"unit": ""},
        {"unit": None},
        {"value": None},
        {"value": 0.5},
        {"value": True},
        {"value": float("inf")},
        {"value": "0"},
        {"evidence": []},
        {"evidence": [{"source_index": 2, "description": "orphan"}]},
        {"coverage": {"eligible": 2, "evaluated": 1}},
        {
            "coverage": {
                "eligible": 2,
                "evaluated": 1,
                "unresolved": [{"source_index": 1, "reason": "unloaded"}],
            }
        },
    ],
)
def test_complete_result_requires_unambiguous_evidence(payload, change):
    with pytest.raises(ValidationError):
        CoordinationResult.model_validate({**payload, **change})


@pytest.mark.parametrize("status", ["partial", "review", "unavailable", "rejected"])
def test_only_measured_result_can_be_zero(payload, status):
    payload["value"] = 0
    assert CoordinationResult.model_validate(payload).value == 0
    payload.update(
        status=status,
        reason="Missing reference",
        coverage={
            "eligible": 2,
            "evaluated": 1,
            "unresolved": [{"source_index": 1, "reason": "missing"}],
        },
    )
    with pytest.raises(ValidationError):
        CoordinationResult.model_validate(payload)
    payload["value"] = None
    assert CoordinationResult.model_validate(payload).value is None
    del payload["reason"]
    with pytest.raises(ValidationError):
        CoordinationResult.model_validate(payload)


def test_transform_and_provenance_require_finite_consistent_units(payload):
    payload["unit"] = "m2"
    t = dict(
        source_frame="local",
        target_frame="world",
        unit_scale=0.001,
        target_unit="m",
        matrix=[[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, 1, 8]],
    )
    payload["evidence"][0].update(transform=t, confidence={"method": "control fit", "score": 0.95})
    result = CoordinationResult.model_validate(payload)
    assert result == CoordinationResult.model_validate_json(result.model_dump_json())
    for changed in [{"unit_scale": 0}, {"target_unit": "mm"}, {"matrix": [[0, 0, 0, 0]] * 3}]:
        payload["evidence"][0]["transform"] = {**t, **changed}
        with pytest.raises(ValidationError):
            CoordinationResult.model_validate(payload)


@pytest.mark.parametrize("name", ["../outside.json", "C:/temp/file", "/tmp/file", "a\\b", "a//b"])
def test_artifact_names_stay_relative(payload, name):
    payload["artifacts"] = [
        {
            "role": "data",
            "media_type": "application/json",
            "member": name,
            "byte_length": 12,
            "sha256": digest("report"),
            "generator": "test",
        }
    ]
    with pytest.raises(ValidationError):
        CoordinationResult.model_validate(payload)
