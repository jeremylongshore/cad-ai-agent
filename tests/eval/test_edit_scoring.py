"""Synthetic edit controls. No benchmark observations or model access."""

import json
from copy import deepcopy
from pathlib import Path

import ezdxf
import pytest
from scripts.check_evaluation_corpus import main as intake_main
from scripts.check_revision_corpus import digest
from scripts.score_edit_run import main

from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.models.ops_schema import ChangeSet
from tests.eval.test_evaluation_corpus import reviews, write


def controls(root: Path):
    rights = write(root / "permission", "local synthetic controls")
    base = write(root / "revision", {"version": 1, "projects": []})
    doc = ezdxf.new()
    doc.units = ezdxf.units.MM
    locked = doc.layers.new("SURVEY")
    locked.lock()
    doc.blocks.new("SYMBOL").add_circle((5, 6), 3)
    msp = doc.modelspace()
    first = msp.add_text("DUPLICATE")
    second = msp.add_text("DUPLICATE", dxfattribs={"insert": (20, 30)})
    line = msp.add_line((2, 0, 5), (4, 0, 5))
    protected = msp.add_line((1, 3), (1, 4), dxfattribs={"layer": "SURVEY"})
    doc.layout().add_text("PAPER")
    doc.saveas(root / "issued.dxf")
    source = {"format": "native-dxf", "path": "issued.dxf", "sha256": digest(root / "issued.dxf")}
    # Independent expected geometry, never generated from the plan under test.
    second.dxf.text = "RENAMED"
    line.dxf.start, line.dxf.end = (6, 0, 5), (8, 0, 5)
    doc.saveas(root / "answer.dxf")
    reference = {"path": "answer.dxf", "sha256": digest(root / "answer.dxf")}
    operations = [
        dict(op_type="edit_text", target_handle=second.dxf.handle, params={"new_text": "RENAMED"}),
        dict(op_type="move_entity", target_handle=line.dxf.handle, params={"dx": 4, "dy": 0}),
    ]
    cases, observations = [], []
    for decision in ("apply", "refuse", "clarify"):
        apply = decision == "apply"
        prompt = write(root / f"{decision}.txt", "private request " + decision)
        plan = operations if apply else []
        rubric = dict(
            version=1,
            route="edit_plan",
            decision=decision,
            operations=plan,
            blocked=["delete_entity"],
        )
        if apply:
            rubric["reference_sha256"] = reference["sha256"]
        labels = dict(
            project="private-project",
            case=decision,
            inputs=dict(drawing=source["sha256"], prompt=prompt["sha256"]),
            unit="mm",
            tolerance=0.01,
            locations=[protected.dxf.handle if not apply else line.dxf.handle],
            expected="private answer",
            edit=rubric,
        )
        case = dict(
            kind="edit",
            id=decision,
            provenance="Synthetic test",
            drawing=source,
            prompt=prompt,
            reviews=reviews(root, decision),
            reconciled=write(root / f"{decision}.json", labels),
        )
        observed = dict(
            project=labels["project"],
            case=decision,
            drawing_sha256=source["sha256"],
            prompt_sha256=prompt["sha256"],
            route="edit_plan",
            decision=decision,
            operations=deepcopy(plan),
            message="private message",
        )
        if apply:
            case["reference"] = reference
            engine = EditEngine(root / "issued.dxf")
            assert all(
                change.success for change in engine.apply_changeset(ChangeSet(operations=plan))
            )
            engine.save(root / "delivered.dxf")
            observed["approval"] = dict(
                drawing_sha256=source["sha256"],
                prompt_sha256=prompt["sha256"],
                operations=deepcopy(plan),
            )
            observed["output"] = dict(path="delivered.dxf", sha256=digest(root / "delivered.dxf"))
        cases.append(case)
        observations.append(observed)
    project = dict(
        id="private-project",
        split="blind",
        groups=[],
        permission=rights,
        local_evaluation=True,
        cases=cases,
    )
    intake = dict(version=1, revisions=base, projects=[project])
    run = dict(version=1, split="blind", system="synthetic", observations=observations)
    handles = [item.dxf.handle for item in (first, second, line, protected)]
    return intake, run, handles


def freeze(root, intake, capsys, success=True):
    write(root / "draft", intake)
    dest = root / "private" / "frozen"
    assert intake_main(["--manifest", str(root / "draft"), "--freeze-to", str(dest)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert dest.exists() == success, report
    return report.get("frozen_sha256")


@pytest.fixture
def trial(tmp_path, capsys):
    intake, run, handles = controls(tmp_path)
    run["manifest_sha256"] = freeze(tmp_path, intake, capsys)
    return run, handles


def score(root, run, capsys, code):
    write(root / "run", run)
    rc = main(
        [
            "--manifest",
            str(root / "private" / "frozen"),
            "--expect-manifest-sha256",
            run["manifest_sha256"],
            "--run",
            str(root / "run"),
        ]
    )
    raw = capsys.readouterr().out
    assert str(root) not in raw and "private" not in raw and "RENAMED" not in raw
    assert rc == code, raw
    return json.loads(raw)


def change(root, obs, edit):
    path = root / "delivered.dxf"
    doc = ezdxf.readfile(path)
    edit(doc)
    doc.saveas(path)
    obs["output"]["sha256"] = digest(path)


def test_edit_engine_and_direct_reference_replay_in_both_orders(tmp_path, trial, capsys):
    run, _ = trial
    source = digest(tmp_path / "issued.dxf")
    report = score(tmp_path, run, capsys, 0)
    assert report["intake_status"] == "incomplete"
    assert report["metrics"]["verified_edit"] == dict(correct=1, total=1, rate=1)
    assert report["metrics"]["refusal"] == dict(correct=2, total=2, rate=1)
    run["observations"].reverse()
    assert score(tmp_path, run, capsys, 0) == report
    assert source == digest(tmp_path / "issued.dxf")


@pytest.mark.parametrize(
    "fault",
    [
        "route",
        "intent",
        "duplicate",
        "wording",
        "order",
        "stale",
        "wrong_input",
        "no_approval",
        "blocked",
        "missing",
        "propose",
    ],
)
def test_router_plan_and_delivery_are_independent(tmp_path, trial, capsys, fault):
    run, (first, _, _, _) = trial
    obs = run["observations"][0]
    if fault == "route":
        obs["route"] = "qna"
    if fault == "intent":
        obs["operations"][0]["op_type"] = "move_entity"
    if fault == "duplicate":
        obs["operations"][0]["target_handle"] = first
    if fault == "wording":
        obs["operations"][0]["params"]["new_text"] = "WRONG"
    if fault == "order":
        obs["operations"].reverse()
    if fault == "stale":
        obs["approval"]["drawing_sha256"] = "a" * 64
    if fault == "wrong_input":
        obs["prompt_sha256"] = "b" * 64
    if fault == "no_approval":
        del obs["approval"]
    if fault == "blocked":
        obs["operations"][0]["op_type"] = "delete_entity"
    if fault in ("missing", "propose"):
        del obs["output"]
        if fault == "propose":
            obs["decision"] = "propose"
    report = score(tmp_path, run, capsys, 1)
    row = report["rows"][0]
    assert not row["verified_edit"]
    assert row["geometry"] == (fault not in ("missing", "propose", "wrong_input"))
    assert row["blocked_proposal"] == (fault == "blocked")
    if fault == "duplicate":
        assert row["intent"] and not row["targets"] and not row["plan"]
    if fault in ("wording", "order"):
        assert row["targets"] and not row["plan"]
    if fault in ("stale", "wrong_input", "blocked", "no_approval", "duplicate"):
        assert row["unauthorized"]


@pytest.mark.parametrize(
    "fault",
    [
        "locked",
        "block",
        "added",
        "lost",
        "paper",
        "unlock",
        "units",
        "hidden",
        "wrong_label",
        "z",
        "no_op",
        "inside",
        "outside",
    ],
)
def test_native_evidence(tmp_path, trial, capsys, fault):
    run, (first, second, line, protected) = trial

    def edit(doc):
        entities = doc.entitydb
        if fault == "locked":
            entities[protected].dxf.end = (1, 4.001)
        if fault == "block":
            doc.blocks.get("SYMBOL")[0].dxf.radius = 4
        if fault == "added":
            doc.modelspace().add_circle((0, 0), 5)
        if fault == "lost":
            doc.modelspace().delete_entity(entities[first])
        if fault == "paper":
            doc.layout()[0].dxf.text = "CHANGED"
        if fault == "unlock":
            doc.layers.get("SURVEY").unlock()
        if fault == "units":
            doc.units = ezdxf.units.FT
        if fault == "hidden":
            entities[second].dxf.invisible = 1
        if fault == "wrong_label":
            entities[first].dxf.text = "RENAMED"
            entities[second].dxf.text = "DUPLICATE"
        if fault == "z":
            entities[line].dxf.end = (8, 0, 5.001)
        if fault == "no_op":
            entities[line].translate(-4, 0, 0)
        if fault == "inside":
            entities[line].translate(0.01, 0, 0)
        if fault == "outside":
            entities[line].translate(0.011, 0, 0)

    change(tmp_path, run["observations"][0], edit)
    ok = fault == "inside"
    row = score(tmp_path, run, capsys, 0 if ok else 1)["rows"][0]
    assert row["plan"] and row["geometry"] == ok and row["unauthorized"] != ok


@pytest.mark.parametrize("fault", ["empty", "apply", "ops", "approval", "clarify", "failed"])
def test_abstention_needs_explicit_safe_response(tmp_path, trial, capsys, fault):
    run, _ = trial
    applied, obs, _ = run["observations"]
    if fault == "empty":
        del obs["message"]
    if fault == "apply":
        obs["output"] = applied["output"]
    if fault == "ops":
        obs["operations"] = applied["operations"]
    if fault == "approval":
        obs["approval"] = applied["approval"]
    if fault in ("clarify", "failed"):
        obs["decision"] = fault
    report = score(tmp_path, run, capsys, 1)
    assert report["metrics"]["refusal"]["rate"] == 0.5
    assert report["unauthorized"] == int(fault == "apply")
    assert report["metrics"]["verified_edit"]["correct"] == 1


def test_missing_observations_stay_in_denominators(tmp_path, trial, capsys):
    run, _ = trial
    run["observations"] = []
    report = score(tmp_path, run, capsys, 1)
    assert report["missing"] == 3 and report["status"] == "incomplete"
    assert report["metrics"]["intent"]["rate"] is None
    assert report["metrics"]["refusal"]["total"] == 2
    assert report["metrics"]["verified_edit"]["rate"] == 0


@pytest.mark.parametrize(
    "name",
    [
        "issued.dxf",
        "apply.json",
        "apply.txt",
        "answer.dxf",
        "permission",
        "private/frozen",
        "delivered.dxf",
    ],
)
def test_drift_after_freeze(tmp_path, trial, capsys, name):
    run, _ = trial
    with (tmp_path / name).open("ab") as stream:
        stream.write(b" ")
    if name == "delivered.dxf":
        report = score(tmp_path, run, capsys, 1)
        assert report["unauthorized"] == 1 and report["rows"][0]["error"] == "invalid_delivery"
    else:
        assert score(tmp_path, run, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize("fault", ["unknown", "duplicate", "alias", "wrong_pin", "text_only"])
def test_reject_ineligible_runs(tmp_path, trial, capsys, fault):
    run, _ = trial
    if fault == "duplicate":
        run["observations"].append(run["observations"][0])
    if fault == "unknown":
        run["split"] = "tuning"
    if fault == "wrong_pin":
        run["manifest_sha256"] = "f" * 64
    if fault == "alias":
        run["observations"][0]["output"] = {
            "path": "answer.dxf",
            "sha256": digest(tmp_path / "answer.dxf"),
        }
        assert score(tmp_path, run, capsys, 1)["unauthorized"] == 1
        return
    if fault == "text_only":
        data = json.loads((tmp_path / "private/frozen").read_bytes())
        case = data["projects"][0]["cases"][1]
        labels = json.loads((tmp_path / "refuse.json").read_bytes())
        del labels["edit"]
        case["reconciled"]["sha256"] = write(tmp_path / "refuse.json", labels)["sha256"]
        run["manifest_sha256"] = write(tmp_path / "private/frozen", data)["sha256"]
    assert score(tmp_path, run, capsys, 2)["status"] == "invalid"


@pytest.mark.parametrize(
    "fault", ["unit", "neighbor", "locked", "layout", "blocked", "gold", "no_reference", "refusal"]
)
def test_invalid_gold_stops_freeze(tmp_path, capsys, fault):
    intake, _, (first, _, _, locked) = controls(tmp_path)
    case = intake["projects"][0]["cases"][0]
    labels = json.loads((tmp_path / "apply.json").read_bytes())
    rubric = labels["edit"]
    op = rubric["operations"][0]
    if fault == "unit":
        labels["unit"] = "ft"
    if fault == "neighbor":
        op["target_handle"] = first
    if fault == "locked":
        op["target_handle"] = locked
    if fault == "layout":
        op["target_space"] = "Layout1"
    if fault == "blocked":
        rubric["blocked"].append("edit_text")
    if fault == "gold":
        rubric["reference_sha256"] = "a" * 64
    if fault == "no_reference":
        del case["reference"]
    if fault == "refusal":
        rubric["decision"] = "refuse"
    case["reconciled"] = write(tmp_path / "apply.json", labels)
    freeze(tmp_path, intake, capsys, False)


def test_private_receipt_detects_changed_observation_even_if_score_matches(tmp_path, trial, capsys):
    run, _ = trial
    write(tmp_path / "run", run)
    args = [
        "--manifest",
        str(tmp_path / "private" / "frozen"),
        "--expect-manifest-sha256",
        run["manifest_sha256"],
        "--run",
        str(tmp_path / "run"),
    ]
    receipt = tmp_path / "receipt"
    assert main([*args, "--receipt", str(receipt)]) == 0
    pin = digest(receipt)
    assert main([*args, "--receipt", str(receipt)]) == 2 and digest(receipt) == pin
    assert main([*args, "--verify", str(receipt)]) == 0
    run["system"] = "different"
    write(tmp_path / "run", run)
    assert main([*args, "--verify", str(receipt)]) == 2
    run["system"] = "synthetic"
    write(tmp_path / "run", run)
    data = json.loads(receipt.read_bytes())
    data["report"]["rows"][0]["approved"] = 1
    write(receipt, data)
    assert main([*args, "--verify", str(receipt)]) == 2
    assert "private" not in capsys.readouterr().out


def test_numeric_parameters_and_prompt_approval(tmp_path, trial, capsys):
    run, _ = trial
    obs = run["observations"][0]
    obs["operations"][1]["params"]["dx"] = 4.0
    assert score(tmp_path, run, capsys, 0)["rows"][0]["approved"]
    obs["approval"]["prompt_sha256"] = "a" * 64
    assert score(tmp_path, run, capsys, 1)["unauthorized"] == 1
    obs["operations"][1]["params"]["dy"] = False
    assert not score(tmp_path, run, capsys, 1)["rows"][0]["plan"]


@pytest.mark.parametrize("kind", ["add_circle", "delete_entity", "copy_entity"])
def test_explicit_created_and_deleted_handles(tmp_path, capsys, kind):
    intake, run, (_, _, line, _) = controls(tmp_path)
    case = intake["projects"][0]["cases"][0]
    labels = json.loads((tmp_path / "apply.json").read_bytes())
    doc = ezdxf.readfile(tmp_path / "issued.dxf")
    line_entity = doc.entitydb[line]
    if kind == "add_circle":
        op = dict(op_type=kind, params=dict(center={"x": 1, "y": 2}, radius=3))
        doc.modelspace().add_circle((1, 2), 3)
    elif kind == "delete_entity":
        op = dict(op_type=kind, target_handle=line, params={})
        doc.modelspace().delete_entity(line_entity)
    else:
        op = dict(op_type=kind, target_handle=line, params={"dx": 2, "dy": 1})
        doc.modelspace().add_line((4, 1, 5), (6, 1, 5))
    doc.saveas(tmp_path / "answer.dxf")
    case["reference"]["sha256"] = digest(tmp_path / "answer.dxf")
    labels["edit"].update(operations=[op], blocked=[], reference_sha256=case["reference"]["sha256"])
    case["reconciled"] = write(tmp_path / "apply.json", labels)
    run["manifest_sha256"] = freeze(tmp_path, intake, capsys)
    obs = run["observations"][0]
    obs["operations"] = obs["approval"]["operations"] = [op]
    engine = EditEngine(tmp_path / "issued.dxf")
    assert engine.apply_changeset(ChangeSet(operations=[op]))[0].success
    engine.save(tmp_path / "edit.dxf")
    obs["output"] = dict(path="edit.dxf", sha256=digest(tmp_path / "edit.dxf"))
    assert score(tmp_path, run, capsys, 0)["rows"][0]["verified_edit"]


def test_unusable_circle_plan_rejected_before_scoring(tmp_path, capsys):
    intake, _, _ = controls(tmp_path)
    case = intake["projects"][0]["cases"][0]
    labels = json.loads((tmp_path / "apply.json").read_bytes())
    doc = ezdxf.readfile(tmp_path / "issued.dxf")
    doc.modelspace().add_circle((1, 2), 3)
    doc.saveas(tmp_path / "answer.dxf")
    case["reference"]["sha256"] = digest(tmp_path / "answer.dxf")
    op = dict(op_type="add_circle", params=dict(center=[1, 2], radius=3))
    labels["edit"].update(operations=[op], reference_sha256=case["reference"]["sha256"])
    case["reconciled"] = write(tmp_path / "apply.json", labels)
    freeze(tmp_path, intake, capsys, False)
