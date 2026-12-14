"""A scanned, rotated sheet uses surveyed reviewer points through approval and replay."""

import hashlib
import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.redline_location import locate_redline

SEED = Path(__file__).parents[1] / "fixtures/revision/footprint"
PDF, DXF = SEED / "piping-scan.pdf", SEED / "piping.dxf"
PAIRS = [
    ((30, 40), (440, 1300)),
    ((30, 200), (760, 1780)),
    ((130, 200), (460, 1980)),
    ((130, 40), (140, 1500)),
]
FLAGS = [f"--control={x},{y}:{mx},{my}" for (x, y), (mx, my) in PAIRS]


def review(*args, pdf=PDF, drawing=DXF):
    return main(["review-redline", str(pdf), str(drawing), *map(str, args)])


def test_manual_registration_replays_on_native_drawing(tmp_path, capsys):
    assert locate_redline(PDF, DXF, 1, 1).status == "needs_review"
    path = tmp_path / "location.json"
    assert (
        main(
            [
                "locate-redline",
                str(PDF),
                str(DXF),
                "--page",
                "1",
                "--slot",
                "1",
                *FLAGS,
                "--save-report",
                str(path),
            ]
        )
        == 0
    )
    loc = json.loads(path.read_bytes())
    assert loc["schema_version"] == 2 and loc["registration_method"] == "reviewer_points"
    assert loc["drawing_sha256"] == hashlib.sha256(DXF.read_bytes()).hexdigest()
    assert loc["frame"]["source_sha256"] == hashlib.sha256(PDF.read_bytes()).hexdigest()
    assert [(c["page_xy"], c["model_xy"]) for c in loc["controls"]] == [
        (list(p), list(m)) for p, m in PAIRS
    ]
    assert all("label" not in c and "handle" not in c for c in loc["controls"])
    assert loc["model_corners"] == [[430, 1480], [400, 1500], [420, 1530], [450, 1510]]
    assert [t["handle"] for t in loc["targets"]] == ["3E", "3F", "40", "41"]
    assert 0 <= loc["max_held_out_error_page_units"] < 1e-8
    approved = tmp_path / "record.json"
    assert (
        review(
            "--page",
            1,
            "--slot",
            1,
            "--registered-handle",
            "3e",
            *FLAGS,
            "--save-preview",
            approved,
        )
        == 0
    )
    saved = json.loads(approved.read_bytes())
    assert saved["schema_version"] == 3 and saved["registration"] == loc
    capsys.readouterr()
    out = tmp_path / "output.dxf"
    assert review("--approve", approved, "--output", out) == 0
    assert json.loads(capsys.readouterr().out)["preview"] == saved
    doc = ezdxf.readfile(out)
    assert doc.entitydb["3E"].dxf.start == (419, 1481, 0) and doc.entitydb["3E"].dxf.end == (
        447,
        1523,
        0,
    )
    assert doc.entitydb["3F"].dxf.start == (454, 1490, 0) and doc.layers.get("Survey").is_locked()
    assert review("--approve", approved, "--output", out) == 2


@pytest.mark.parametrize(
    ("pairs", "slot", "reason"),
    [
        (PAIRS[:3], 1, "at least four"),
        (PAIRS[:3] + [PAIRS[0]], 1, "its own"),
        (PAIRS[:3] + [((-1, 40), PAIRS[3][1])], 1, "displayed PDF crop"),
        (PAIRS[:3] + [(PAIRS[3][0], (240, 1600))], 1, "disagree"),
        ([(p, (i * 10, 50)) for i, (p, _) in enumerate(PAIRS)], 1, "two-dimensional area"),
        (PAIRS, 3, "enclosed"),
    ],
)
def test_failed_manual_fit_withholds_targets(pairs, slot, reason):
    report = locate_redline(PDF, DXF, 1, slot, pairs)
    assert report.status == "needs_review" and reason in report.message
    assert report.model_corners is None and not report.targets


def test_points_must_belong_to_registered_review_and_be_finite(tmp_path):
    assert review("--page", 1, "--slot", 1, "--handle", "3E", *FLAGS) == 2
    assert review("--page", 1, "--slot", 1, "--registered-handle", "3E", "--control=NaN,0:0,0") == 2
    assert review("--page", 1, "--slot", 1, "--registered-handle", "3F", *FLAGS) == 1
    assert review("--page", 1, "--slot", 1, "--registered-handle", "42", *FLAGS) == 1


@pytest.mark.parametrize(
    "change", ["swapped", "shifted", "slot", "hash", "drawing", "pdf", "override"]
)
def test_manual_approval_rechecks_sources_and_controls(tmp_path, change):
    saved = tmp_path / "record.json"
    assert (
        review(
            "--page", 1, "--slot", 1, "--registered-handle", "3E", *FLAGS, "--save-preview", saved
        )
        == 0
    )
    data = json.loads(saved.read_bytes())
    pdf, native = PDF, DXF
    controls = data["registration"]["controls"]
    if change == "swapped":
        controls[0]["model_xy"], controls[1]["model_xy"] = (
            controls[1]["model_xy"],
            controls[0]["model_xy"],
        )
    elif change == "shifted":
        controls[2]["page_xy"][0] += 2
    elif change == "slot":
        data["markup"]["slot"] = 2
    elif change == "hash":
        data["registration"]["drawing_sha256"] = "0" * 64
    elif change == "drawing":
        native = tmp_path / "altered.dxf"
        native.write_bytes(DXF.read_bytes() + b"\n")
    elif change == "pdf":
        pdf = tmp_path / "altered.pdf"
        pdf.write_bytes(PDF.read_bytes() + b"\n")
    saved.write_text(json.dumps(data))
    out = tmp_path / "unexpected.dxf"
    extra = FLAGS if change == "override" else []
    assert review("--approve", saved, "--output", out, *extra, pdf=pdf, drawing=native) == 2
    assert not out.exists()


def test_reopen_registration_uses_only_source_bound_pairs(tmp_path, capsys):
    location = locate_redline(PDF, DXF, 1, 1, PAIRS).model_dump(mode="json")
    saved = tmp_path / "manual.json"
    # Derived data belongs to the previous comment and must never supply targets.
    location.update(targets=[], model_corners=None, status="needs_review")
    saved.write_text(json.dumps(location))
    pdf, drawing = tmp_path / "renamed.pdf", tmp_path / "renamed.dxf"
    pdf.write_bytes(PDF.read_bytes())
    drawing.write_bytes(DXF.read_bytes())
    path = tmp_path / "review.json"
    flags = ("--page", 1, "--slot", 2, "--registered-handle", "3E", "--registration", saved)
    assert review(*flags, "--save-preview", path, pdf=pdf, drawing=drawing) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["registration"] == locate_redline(PDF, DXF, 1, 2, PAIRS).model_dump(mode="json")
    result = tmp_path / "reviewed.dxf"
    assert review("--approve", path, "--output", result) == 0
    doc = ezdxf.readfile(result)
    assert doc.entitydb["3E"].dxf.start == (413, 1484, 0)
    assert doc.entitydb["3F"].dxf.start == (454, 1490, 0)
    assert doc.layers.get("Survey").is_locked()
    assert (
        review("--approve", path, "--output", tmp_path / "unused.dxf", "--registration", saved) == 2
    )
    with pytest.raises(SystemExit) as conflict:
        review(*flags, *FLAGS)
    assert conflict.value.code == 2
    assert review("--page", 1, "--slot", 2, "--handle", "3E", "--registration", saved) == 2

    for patch in (
        {"frame": {**location["frame"], "source_sha256": "0" * 64}},
        {"frame": {**location["frame"], "page": 2}},
        {"frame": {**location["frame"], "width": 999}},
        {"drawing_sha256": "0" * 64},
        {"registration_method": "other"},
        {"schema_version": 1},
    ):
        saved.write_text(json.dumps({**location, **patch}))
        assert review(*flags) == 2
    saved.write_text("{")
    assert review(*flags) == 2


def test_reopen_partial_registration_preserves_review_status(tmp_path, capsys):
    saved = tmp_path / "partial.json"
    saved.write_text(locate_redline(PDF, DXF, 1, 1, PAIRS[:3]).model_dump_json())
    assert (
        main(
            [
                "locate-redline",
                str(PDF),
                str(DXF),
                "--page",
                "1",
                "--slot",
                "2",
                "--registration",
                str(saved),
            ]
        )
        == 1
    )
    report = json.loads(capsys.readouterr().out)
    assert len(report["controls"]) == 3
    assert report["markup"]["slot"] == 2 and report["model_corners"] is None
