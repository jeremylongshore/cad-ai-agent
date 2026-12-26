"""Replay receipts against native source geometry without trusting recorded measurements."""

import json
from pathlib import Path

import ezdxf
import pytest

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.dimension_delivery import replay_delivery
from cad_dxf_agent.core.edit_engine import EditEngine
from cad_dxf_agent.core.plan_converter import drawing_digest
from cad_dxf_agent.models.ops_schema import ChangeSet, EditOperation, OpType

SOURCE = Path(__file__).parents[1] / "fixtures/revision/dimensions/styled.dxf"


@pytest.fixture
def delivery(tmp_path):
    issued = tmp_path / "issued.dxf"
    engine = EditEngine(SOURCE)
    results = engine.apply_changeset(
        ChangeSet(
            operations=[
                EditOperation(op_type=OpType.SCALE_ENTITY, target_handle=h, params={"factor": 1.5})
                for h in ("31", "79")
            ]
        )
    )
    assert all(r.success for r in results)
    engine.save(issued)
    receipt = {
        "version": 1,
        "drivers": ["31", "79"],
        "source_sha256": drawing_digest(SOURCE),
        "output_sha256": drawing_digest(issued),
        "dimension_updates": [u.model_dump(mode="json") for u in engine.dimension_updates],
    }
    return issued, receipt


def test_native_receipt_and_cli_replay(delivery, tmp_path, capsys):
    issued, receipt = delivery
    argv = ["dimensions", str(SOURCE), "--issued", str(issued)]
    output = tmp_path / "receipt.json"
    assert main([*argv, "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == receipt
    assert "7A · 50 → 75" in capsys.readouterr().out
    assert main([*argv, "--verify", str(output), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == receipt
    assert main([*argv, "--verify", str(output), "--edit", "31"]) == 2
    assert main([*argv, "--delete", "31"]) == 2
    assert main([*argv, "--output", str(output)]) == 2
    assert json.loads(output.read_text()) == receipt
    output.write_text("null")
    assert main([*argv, "--verify", str(output)]) == 2


@pytest.mark.parametrize("case", ["omitted", "driver", "duplicate", "before", "boolean", "pair"])
def test_incomplete_or_false_receipt(delivery, case):
    issued, receipt = delivery
    entries = receipt["dimension_updates"]
    if case == "omitted":
        entries.pop(0)
    elif case == "driver":
        receipt["drivers"].pop()
        entries.pop()
    elif case == "duplicate":
        entries.append(entries[0])
    elif case == "before":
        entries[0]["before"] += 1
    elif case == "boolean":
        receipt["version"] = True
    else:
        receipt["source_sha256"] = receipt["output_sha256"]
    with pytest.raises(ValueError):
        replay_delivery(SOURCE, issued, [], receipt)


@pytest.mark.parametrize("case", ["label", "duplicate", "block", "endpoint", "units", "deleted"])
def test_changed_native_drawing_even_with_fresh_hash(delivery, case):
    issued, receipt = delivery
    doc = ezdxf.readfile(issued)
    dim = doc.entitydb["33"]
    if case == "label":
        dim.get_geometry_block().query("MTEXT").first.text = "120"
    elif case == "duplicate":
        doc.modelspace().add_entity(dim.copy())
    elif case == "block":
        doc.blocks.new("*D999")
    elif case == "endpoint":
        doc.entitydb["31"].dxf.end = (179, 0, 0)
    elif case == "units":
        doc.units = 1
    else:
        doc.modelspace().delete_entity(doc.entitydb["31"])
    doc.saveas(issued)
    receipt["output_sha256"] = drawing_digest(issued)
    with pytest.raises(ValueError):
        replay_delivery(SOURCE, issued, [], receipt)


@pytest.mark.parametrize("name", ["styled", "shop", "angles-mm"])
def test_revision_rehearsal_preserves_decisions_and_matches_delivery(name, tmp_path, capsys):
    from math import sqrt

    from cad_dxf_agent.cli.main import main as revision

    source = SOURCE.with_name(name + ".dxf")
    proposed = tmp_path / "proposed.dxf"
    output = tmp_path / "issued.dxf"
    doc = ezdxf.readfile(source)
    if name == "angles-mm":
        doc.entitydb["32"].dxf.end = (20, 20 * sqrt(3), 0)
        doc.entitydb["33"].dxf.radius = 30
    else:
        doc.entitydb["31"].dxf.end = (180, 0, 0)
    doc.saveas(proposed)
    pair = [str(source), str(proposed)]
    before = [drawing_digest(p) for p in pair]
    assert revision(["--json", "dry-run", *pair, "--dimensions"]) == 1
    result = json.loads(capsys.readouterr().out)
    rehearsal = result["dimension_rehearsal"]
    assert rehearsal["report"]["source_sha256"] == before[0]
    assert revision(["dry-run", *pair, "--dimensions"]) == 1
    text = capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [proposed]
    assert [drawing_digest(p) for p in pair] == before
    if name == "shop":
        assert rehearsal["failures"] and not rehearsal["updates"]
        assert "Blocked" in text and "Saved style would change" in text
        return
    if name == "angles-mm":
        assert any(row["status"] == "pending" for row in result["ops"])
        assert "90° → 60°" in text and "Ø60" in text
    else:
        assert "120 → 180 · prints FIELD" in text and "detached" in text
    assert not rehearsal["failures"]
    assert revision(["apply", *pair, "--approve-all", "--output", str(output)]) == 1
    receipt = replay_delivery(source, output, [], None)
    assert receipt.model_dump(mode="json")["dimension_updates"] == rehearsal["updates"]
