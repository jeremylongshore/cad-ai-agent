"""Test CLI command functions with comparison_factory DXF pairs."""

from __future__ import annotations

import hashlib
import json
from argparse import Namespace

import ezdxf
import pytest

from cad_dxf_agent.cli.commands import (
    cmd_align,
    cmd_apply,
    cmd_bundle,
    cmd_diff,
    cmd_explain,
)
from tests.helpers.comparison_factory import (
    make_complex_pair,
    make_identical_pair,
    make_low_confidence_text_pair,
    make_moved_entity_pair,
    make_offset_pair,
)


class TestCmdDiff:
    def test_contradictory_anchors_preserve_previous_output(self, tmp_path, capsys):
        from cad_dxf_agent.cli.main import main

        master, revision = make_offset_pair(tmp_path, dx=5, dy=3)
        output = tmp_path / "review"
        args = ["--json", "diff", str(master), str(revision), "--output-dir", str(output)]
        good = ["--control-points", "0,0:5,3", "100,0:105,3"]
        assert main([*args, *good]) == 0
        previous = {p.name: p.read_bytes() for p in output.iterdir()}
        assert "diff_overlay.dxf" in previous
        capsys.readouterr()
        assert main([*args, "--control-points", "0,0:5,3", "100,0:5,3"]) == 2
        rejected = capsys.readouterr()
        assert not rejected.out and "same revision point" in rejected.err
        assert {p.name: p.read_bytes() for p in output.iterdir()} == previous

    def test_identical_returns_0(self, tmp_path, capsys):
        master, revision = make_identical_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            tolerance=1.0,
            output_dir=None,
            json=False,
            verbose=False,
        )
        rc = cmd_diff(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "unchanged" in out.lower() or "total" in out.lower()

    def test_changes_returns_1(self, tmp_path, capsys):
        master, revision = make_moved_entity_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            tolerance=1.0,
            output_dir=None,
            json=False,
            verbose=False,
        )
        rc = cmd_diff(args)
        assert rc == 1

    def test_output_dir_creates_files(self, tmp_path):
        dxf_dir = tmp_path / "dxf"
        dxf_dir.mkdir()
        master, revision = make_complex_pair(dxf_dir)
        out_dir = tmp_path / "output"
        args = Namespace(
            master=str(master),
            revision=str(revision),
            tolerance=1.0,
            output_dir=str(out_dir),
            json=False,
            verbose=False,
        )
        cmd_diff(args)
        assert (out_dir / "changelog.json").exists()
        assert (out_dir / "changelog.txt").exists()

    def test_json_output(self, tmp_path, capsys):
        master, revision = make_moved_entity_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            tolerance=1.0,
            output_dir=None,
            json=True,
            verbose=False,
        )
        cmd_diff(args)
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "summary" in data
        assert "total_changes" in data

    def test_diff_with_structural_profile(self, tmp_path, capsys):
        master, revision = make_moved_entity_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            tolerance=1.0,
            output_dir=None,
            json=False,
            verbose=False,
            profile="structural",
        )
        rc = cmd_diff(args)
        # structural profile filters to LINE/LWPOLYLINE — should still work
        assert rc in (0, 1)

    def test_missing_master_raises(self, tmp_path):
        _, revision = make_identical_pair(tmp_path)
        args = Namespace(
            master="/nonexistent/master.dxf",
            revision=str(revision),
            tolerance=1.0,
            output_dir=None,
            json=False,
            verbose=False,
        )
        with pytest.raises(FileNotFoundError):
            cmd_diff(args)

    def test_missing_revision_raises(self, tmp_path):
        master, _ = make_identical_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision="/nonexistent/revision.dxf",
            tolerance=1.0,
            output_dir=None,
            json=False,
            verbose=False,
        )
        with pytest.raises(FileNotFoundError):
            cmd_diff(args)


class TestCmdAlign:
    def test_align_with_control_points(self, tmp_path, capsys):
        master, revision = make_offset_pair(tmp_path, dx=5.0, dy=3.0)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            confidence=0.3,
            max_residual=20.0,
            control_points=["0,0:5,3", "100,0:105,3"],
            json=False,
            verbose=False,
        )
        rc = cmd_align(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "manual" in out.lower()


class TestCmdApply:
    def test_apply_approve_all(self, tmp_path):
        dxf_dir = tmp_path / "dxf"
        dxf_dir.mkdir()
        master, revision = make_moved_entity_pair(dxf_dir)
        output = tmp_path / "result" / "out.dxf"
        args = Namespace(
            master=str(master),
            revision=str(revision),
            output=str(output),
            approve_all=True,
            json=False,
            verbose=False,
        )
        rc = cmd_apply(args)
        assert rc == 1  # changes applied
        assert output.exists()
        # Original master unchanged
        assert master.exists()

    def test_apply_rejects_source_changed_during_save(self, tmp_path, monkeypatch, capsys):
        from ezdxf.document import Drawing

        from cad_dxf_agent.cli.main import main

        master, revision = make_moved_entity_pair(tmp_path)
        output = tmp_path / "delivered.dxf"
        previous = master.read_bytes()
        output.write_bytes(previous)
        save = Drawing.saveas

        def change_during_save(drawing, *args, **kwargs):
            save(drawing, *args, **kwargs)
            revision.write_bytes(previous)

        monkeypatch.setattr(Drawing, "saveas", change_during_save)
        assert (
            main(["apply", str(master), str(revision), "--output", str(output), "--approve-all"])
            == 2
        )
        assert "Compare the drawings again" in capsys.readouterr().err
        assert output.read_bytes() == master.read_bytes() == previous

    def test_bulk_approval_preserves_output_and_records_unsafe_match_in_partial_bundle(
        self, tmp_path
    ):
        from cad_dxf_agent.cli.main import main

        master, revision = make_low_confidence_text_pair(tmp_path)
        original = master.read_bytes()
        output = tmp_path / "delivered.dxf"
        output.write_bytes(original)
        assert (
            main(["apply", str(master), str(revision), "--output", str(output), "--approve-all"])
            == 2
        )
        assert output.read_bytes() == master.read_bytes() == original

        bundle = tmp_path / "bundle"
        assert (
            main(
                [
                    "bundle",
                    str(master),
                    str(revision),
                    "--output-dir",
                    str(bundle),
                    "--approve-all",
                    "--reviewer",
                    "Shift B",
                ]
            )
            == 2
        )
        metadata = json.loads((bundle / "run_metadata.json").read_text())
        assert (
            metadata["apply_outcome"],
            metadata["success_count"],
            metadata["failure_count"],
        ) == ("partial", 1, 1)
        operations = json.loads((bundle / "apply_result.json").read_text())["applied"]
        (failed,) = [op for op in operations if not op["success"]]
        assert "requires force_approve" in failed["error"]
        partial = bundle / metadata["partial_drawing"]
        assert metadata["output_drawing"] == {
            "filename": partial.name,
            "sha256": hashlib.sha256(partial.read_bytes()).hexdigest(),
        }
        review = metadata["review"]
        decisions = {item["op_id"]: item for item in review["approval_set"]["decisions"]}
        requested = {op["op_id"]: op for op in review["operations"]}
        assert set(requested) == set(decisions) == {op["op_id"] for op in operations}
        assert decisions[failed["op_id"]]["reviewer"] == {
            "source": "cli_label",
            "identifier": "Shift B",
        }
        assert requested[failed["op_id"]]["target_handle"] == failed["entity_handle"]
        assert all(
            d["reviewer"] is None for d in decisions.values() if d["status"] == "auto_approved"
        )
        drawing = ezdxf.readfile(partial)
        assert drawing.entitydb[failed["entity_handle"]].dxf.text == "AAA"
        assert len(drawing.modelspace().query("LINE")) == 1

    def test_apply_no_changes(self, tmp_path):
        master, revision = make_identical_pair(tmp_path)
        output = tmp_path / "out.dxf"
        args = Namespace(
            master=str(master),
            revision=str(revision),
            output=str(output),
            approve_all=True,
            json=False,
            verbose=False,
        )
        rc = cmd_apply(args)
        assert rc == 0


class TestCmdBundle:
    def test_pending_and_auto_decisions_in_offline_bundle(self, tmp_path):
        from cad_dxf_agent.cli.main import main

        master, revision = make_low_confidence_text_pair(tmp_path)
        out = tmp_path / "bundle"
        args = ["bundle", str(master), str(revision), "--output-dir", str(out)]
        assert main([*args, "--reviewer", "Shift B"]) == 2
        assert main([*args, "--approve-all", "--reviewer", " "]) == 2
        assert not out.exists()
        assert main(args) == 1
        metadata = json.loads((out / "run_metadata.json").read_text())
        decisions = metadata["review"]["approval_set"]["decisions"]
        assert {d["status"] for d in decisions} == {"pending", "auto_approved"}
        assert all(d["reviewer"] is None for d in decisions)
        assert all(d["reason"] and d["decided_at"] for d in decisions)

    def test_bundle_creates_metadata(self, tmp_path):
        dxf_dir = tmp_path / "dxf"
        dxf_dir.mkdir()
        master, revision = make_moved_entity_pair(dxf_dir)
        out_dir = tmp_path / "bundle"
        args = Namespace(
            master=str(master),
            revision=str(revision),
            output_dir=str(out_dir),
            approve_all=True,
            json=False,
            verbose=False,
        )
        rc = cmd_bundle(args)
        assert rc == 1
        assert (out_dir / "run_metadata.json").exists()
        assert (out_dir / "changelog.json").exists()

    def test_bundle_no_changes(self, tmp_path):
        master, revision = make_identical_pair(tmp_path)
        out_dir = tmp_path / "bundle"
        args = Namespace(
            master=str(master),
            revision=str(revision),
            output_dir=str(out_dir),
            approve_all=True,
            json=False,
            verbose=False,
        )
        rc = cmd_bundle(args)
        assert rc == 0


class TestCmdExplain:
    def test_explain_outputs_changelog(self, tmp_path, capsys):
        master, revision = make_moved_entity_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            json=False,
            verbose=False,
        )
        rc = cmd_explain(args)
        assert rc == 1  # changes found
        out = capsys.readouterr().out
        assert "CHANGE LOG" in out

    def test_explain_no_changes(self, tmp_path, capsys):
        master, revision = make_identical_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            json=False,
            verbose=False,
        )
        rc = cmd_explain(args)
        assert rc == 0

    def test_explain_json(self, tmp_path, capsys):
        master, revision = make_complex_pair(tmp_path)
        args = Namespace(
            master=str(master),
            revision=str(revision),
            json=True,
            verbose=False,
        )
        cmd_explain(args)
        out = capsys.readouterr().out
        data = json.loads(out)
        assert "entries" in data
