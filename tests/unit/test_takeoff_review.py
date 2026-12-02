import csv
import hashlib
import io
import json
from pathlib import Path

import pytest

from cad_dxf_agent.cli.analyze import main


@pytest.fixture
def schedule(tmp_path, capsys):
    root = Path(__file__).resolve().parents[1] / "fixtures/revision/clean"
    assert (
        main(
            [
                "compare-takeoff",
                str(root / "master.dxf"),
                str(root / "revision.dxf"),
                "--unit",
                "ft",
                "--json",
            ]
        )
        == 0
    )
    p = tmp_path / "schedule.json"
    p.write_text(capsys.readouterr().out)
    return p


def run(path, *args):
    return main(["review-takeoff", str(path), *map(str, args)])


def test_review_handoff_preserves_measurements_and_history(schedule, tmp_path, capsys):
    original = schedule.read_bytes()
    rows = json.loads(original)["rows"]
    row = next(r for r in rows if r["scope"] == "STRUCTURAL")
    prefix = row["row_id"][:12]
    accepted, corrected, rfi, reopened = [tmp_path / f"{i}.json" for i in range(4)]
    assert (
        run(
            schedule,
            "--row",
            prefix,
            "--accept",
            "--reviewer",
            "Li",
            "--minutes",
            "2",
            "--save",
            accepted,
        )
        == 0
    )
    assert (
        run(
            accepted,
            "--row",
            prefix,
            "--correct",
            295,
            330,
            "--note",
            "@Site verification",
            "--reviewer",
            "Jo",
            "--minutes",
            "3.5",
            "--save",
            corrected,
        )
        == 0
    )
    capsys.readouterr()
    assert run(corrected, "--csv") == 0
    exported = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    record = next(r for r in exported if r["Row ID"] == row["row_id"])
    assert record["Reviewed delta"] == "35.0" and record["Measured delta"] == "32.8"
    assert record["Recorded minutes"] == "5.5" and record["Note or RFI"] == "'@Site verification"
    assert (
        run(
            corrected,
            "--row",
            prefix,
            "--rfi",
            "Does the detail supersede the plan?",
            "--reviewer",
            "Jo",
            "--save",
            rfi,
        )
        == 0
    )
    capsys.readouterr()
    assert run(rfi, "--csv") == 0
    record = next(
        r
        for r in csv.DictReader(io.StringIO(capsys.readouterr().out))
        if r["Row ID"] == row["row_id"]
    )
    assert record["Review status"] == "rfi" and record["Reviewed delta"] == ""
    assert run(rfi, "--row", prefix, "--reopen", "--reviewer", "Li", "--save", reopened) == 0
    data = json.loads(reopened.read_text())
    assert data["schedule"] == json.loads(original)
    assert [a["decision"] for a in data["actions"]] == ["accepted", "corrected", "rfi", "reopened"]
    assert all(a["recorded_at"].endswith("Z") for a in data["actions"])
    assert schedule.read_bytes() == original
    prior = reopened.read_bytes()
    assert run(corrected, "--save", reopened) == 2 and reopened.read_bytes() == prior


def test_review_rejects_stale_schedule_and_invalid_decisions(schedule, tmp_path, capsys):
    path = tmp_path / "saved.json"
    assert run(schedule, "--save", path) == 0
    data = json.loads(path.read_text())
    data["schedule"]["before"]["sha256"] = hashlib.sha256(b"replacement").hexdigest()
    path.write_text(json.dumps(data))
    assert run(path) == 2
    assert "has changed" in capsys.readouterr().err
    item = next(r for r in json.loads(schedule.read_text())["rows"] if r["unit"] == "ea")
    for options in (
        ["--correct", "1", "2.5", "--note", "check"],
        ["--correct", "-1", "2", "--note", "check"],
        ["--correct", "1", "2"],
        ["--rfi", " "],
        ["--accept", "--minutes", "nan"],
        ["--reopen"],
    ):
        assert run(schedule, "--row", item["row_id"], "--reviewer", "Li", "--json", *options) == 2


def test_unavailable_ambiguous_and_unknown_rows(schedule, capsys):
    data = json.loads(schedule.read_text())
    r1, r2 = data["rows"][:2]
    r1.update(row_id="abcd" + "1" * 60, before=None, delta=None, status="review")
    r2["row_id"] = "abcd" + "2" * 60
    schedule.write_text(json.dumps(data))
    assert run(schedule, "--row", "abcd") == 2
    assert "Ambiguous" in capsys.readouterr().err
    assert run(schedule, "--row", "0000") == 2
    assert run(schedule, "--row", r1["row_id"], "--accept", "--reviewer", "Jo", "--json") == 2
    assert (
        run(
            schedule,
            "--row",
            r1["row_id"],
            "--correct",
            "0",
            "2",
            "--note",
            "Site measurement",
            "--reviewer",
            "Jo",
            "--json",
        )
        == 0
    )


def test_verify_corrected_schedule_with_renamed_sources_before_issuing(schedule, tmp_path, capsys):
    root = Path(__file__).resolve().parents[1] / "fixtures/revision/clean"
    old, new = tmp_path / "issued.DXF", tmp_path / "addendum.dxf"
    old.write_bytes((root / "master.dxf").read_bytes())
    new.write_bytes((root / "revision.dxf").read_bytes())
    verify = ["--verify", "--before", old, "--after", new]
    original = json.loads(schedule.read_bytes())
    row = next(r for r in original["rows"] if r["scope"] == "STRUCTURAL")
    review, output = tmp_path / "review.json", tmp_path / "reviewed.csv"
    assert (
        run(
            schedule,
            *verify,
            "--row",
            row["row_id"],
            "--correct",
            295,
            330,
            "--note",
            "Field measurement",
            "--reviewer",
            "Jo",
            "--save",
            review,
        )
        == 0
    )
    capsys.readouterr()
    assert run(review, *verify, "--csv-file", output) == 0
    assert f"all {len(original['rows'])} measured rows" in capsys.readouterr().err
    saved = output.read_bytes()
    record = next(
        r for r in csv.DictReader(io.StringIO(saved.decode())) if r["Row ID"] == row["row_id"]
    )
    assert record["Measured delta"] == "32.8" and record["Reviewed delta"] == "35.0"
    assert run(review, *verify, "--csv") == 0
    assert capsys.readouterr().out == saved.decode()
    assert run(review, *verify, "--csv-file", output) == 2 and output.read_bytes() == saved
    assert run(review, *verify, "--json") == 0
    assert json.loads(capsys.readouterr().out) == json.loads(review.read_bytes())


@pytest.mark.parametrize(
    "fault", ["changed bytes", "swapped files", "other row handles", "false delta"]
)
def test_verification_failure_prevents_exports_and_signoff(schedule, tmp_path, capsys, fault):
    root = Path(__file__).resolve().parents[1] / "fixtures/revision/clean"
    before, after = root / "master.dxf", root / "revision.dxf"
    rows = json.loads(schedule.read_bytes())
    if fault == "swapped files":
        before, after = after, before
    elif fault == "changed bytes":
        after = tmp_path / "changed.dxf"
        after.write_bytes((root / "revision.dxf").read_bytes() + b"\n")
    elif fault == "other row handles":
        rows["rows"][0]["before_items"][0]["entity_handles"] = ["BAD"]
    else:
        rows["rows"][0]["delta"] = 42
    schedule.write_text(json.dumps(rows))
    args = ["--verify", "--before", before, "--after", after, "--row", rows["rows"][-1]["row_id"]]
    for mode in ["--csv", "--json"]:
        assert run(schedule, *args, mode) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and (
            "hash differs" in captured.err or "do not reproduce" in captured.err
        )
    for path, mode in [
        (tmp_path / "issued.csv", "--csv-file"),
        (tmp_path / "accepted.json", "--save"),
    ]:
        action = ["--accept", "--reviewer", "Jo"] if mode == "--save" else []
        assert run(schedule, *args, *action, mode, path) == 2
        assert not path.exists()
        path.write_bytes(b"prior delivery")
        assert run(schedule, *args, *action, mode, path) == 2
        assert path.read_bytes() == b"prior delivery"


def test_verification_replays_original_v1_rules_without_rendering(tmp_path, capsys):
    from cad_dxf_agent.core.takeoff_comparison import compare_takeoff

    root = Path(__file__).resolve().parents[1] / "fixtures/dxf_zoo/sourced"
    first, second = root / "jscad-2Darcs.dxf", root / "jscad-2Dcircles.dxf"
    old = compare_takeoff(first, second, unit="in", version=1).model_dump(mode="json")
    old.pop("version")
    saved = tmp_path / "legacy.json"
    saved.write_text(json.dumps(old))
    assert run(saved, "--verify", "--before", first, "--after", second) == 0
    assert "measurement version 1" in capsys.readouterr().err
    assert run(saved, "--verify", "--before", first) == 2
