"""A title-block approval belongs to the complete reviewed set of drawings."""

from hashlib import sha256
from zipfile import ZipFile

import ezdxf
import pytest
from ezdxf import xref

from cad_dxf_agent.cli.analyze import main
from cad_dxf_agent.core.issue_revision import issue_revision, verify_issue
from cad_dxf_agent.core.review import ReviewError
from cad_dxf_agent.core.revision_table import review_table
from cad_dxf_agent.core.xref_geometry import GeometryRequest, review_geometry
from cad_dxf_agent.core.xref_graph import XrefRequest, package_xrefs, resolve_xrefs
from cad_dxf_agent.models.revision_table import RevisionEntry, RowApproval, Selection
from tests.fixtures.revision.xrefs.build_set import write
from tests.unit.test_issue_revision import ENTRY, ROWS, SHEET, signatures

ROOT = SHEET.parents[1] / "xrefs"
COMBINED = ROOT / "combined.zip"
RAIL = "steel/rail.dxf"
ROW = Selection(layout="A-101", target="4D", rows=ROWS, entry=RevisionEntry(**ENTRY))


def package(bundle, target):
    request = XrefRequest(archive=bundle, host="host.dxf")
    package_xrefs(request, resolve_xrefs(request), target)
    return target


def approve(source, archive):
    proposal = review_table(source, ROW, drawing_set=archive)
    raw = proposal.model_dump_json(indent=2).encode()
    return raw, RowApproval(preview_sha256=sha256(raw).hexdigest(), reviewer="Operator")


@pytest.fixture
def host(tmp_path):
    target = tmp_path / "host.dxf"
    with ZipFile(COMBINED) as original:
        target.write_bytes(original.read(target.name))
    return target


def variant(tmp_path, kind):
    destination = tmp_path / (kind + ".zip")
    with ZipFile(COMBINED) as original, ZipFile(destination, "x") as changed:
        for name in original.namelist():
            if name != RAIL:
                changed.writestr(name, original.read(name))
            elif kind == "cycle":
                path = tmp_path / "rail.dxf"
                path.write_bytes(original.read(name))
                doc = ezdxf.readfile(path)
                xref.attach(doc, block_name="Return", filename="../host.dxf")
                write(changed, name, doc)
            elif kind == "extended":
                with ZipFile(ROOT / "extended.zip") as other:
                    changed.writestr(name, other.read(name))
    return destination


@pytest.mark.parametrize("kind", ["missing", "cycle"])
def test_incomplete_set_blocks_bare_issue_and_recovers_with_review(host, tmp_path, kind):
    broken = XrefRequest(archive=variant(tmp_path, kind), host="host.dxf")
    original = host.read_bytes()
    scene = review_geometry(GeometryRequest(original=broken))
    links = scene.original.links
    assert not scene.complete and links.coverage == "incomplete"
    assert set(links.quantity_gaps) == {"Model"}
    assert [links.references[i].status for i in links.quantity_gaps["Model"]] == [kind, kind]
    if kind == "cycle":
        assert links.references[links.quantity_gaps["Model"][0]].cycle == (
            "host.dxf",
            "discipline/frame.dxf",
            RAIL,
            "host.dxf",
        )
    assert all(layout.complete for layout in scene.original.layouts if layout.layout != "Model")
    assert any(p.owner == "survey/rail.dxf" for p in scene.original.layouts[0].paths)
    target = tmp_path / "issue"
    with pytest.raises(ReviewError, match="Resolve all"):
        package_xrefs(broken, links, tmp_path / "bad.zip")
    blocked = review_table(host, ROW)
    assert blocked.destination is None and "Incomplete drawing set" in blocked.problems[0]
    raw = blocked.model_dump_json().encode()
    approval = RowApproval(preview_sha256=sha256(raw).hexdigest(), reviewer="Operator")
    with pytest.raises(ReviewError, match="Incomplete drawing set"):
        issue_revision(host, raw, approval, target)
    repaired = package(COMBINED, tmp_path / "fixed.zip")
    with pytest.raises(ReviewError, match="differs"):
        issue_revision(host, raw, approval, target, drawing_set=repaired)
    assert not target.exists()
    issued = issue_revision(host, *approve(host, repaired), target, drawing_set=repaired)
    assert issued.row == 2 and issued.dimensions_checked == 1
    assert verify_issue(host, target, drawing_set=repaired) == issued
    assert host.read_bytes() == original


def test_identical_host_different_rail_refuses_stale_approval(host, tmp_path):
    first = package(COMBINED, tmp_path / "original.zip")
    second = package(variant(tmp_path, "extended"), tmp_path / "new.zip")
    raw, approval = approve(host, first)
    target = tmp_path / "issue"
    with pytest.raises(ReviewError, match="differs"):
        issue_revision(host, raw, approval, target, drawing_set=second)
    with pytest.raises(ReviewError, match="Supply the reviewed"):
        issue_revision(host, raw, approval, target)
    assert not target.exists()
    args = approve(host, second)
    receipt = issue_revision(host, *args, target, drawing_set=second)
    prior = signatures(target)
    assert issue_revision(host, *args, target, drawing_set=second) == receipt
    assert signatures(target) == prior
    delivered = target / "issued-set.zip"
    with ZipFile(delivered) as z, ZipFile(second) as original:
        assert z.read("host.dxf") == (target / "issued.dxf").read_bytes()
        for name in (RAIL, "discipline/frame.dxf", "survey/rail.dxf"):
            assert z.read(name) == original.read(name)
    delivered.write_bytes(first.read_bytes())
    with pytest.raises(ReviewError, match="differs"):
        verify_issue(host, target, drawing_set=second)


def test_cli_issue_with_portable_set(host, tmp_path, capsys):
    archive = package(COMBINED, tmp_path / "verified.zip")
    args = [str(host), "--drawing-set", str(archive)]
    assert main(["revision-table", *args]) == 2
    assert "row selection" in capsys.readouterr().err
    preview = tmp_path / "proposal.json"
    out = tmp_path / "issued"
    rows = [arg for row in ROWS for arg in ("--row", *row)]
    assert (
        main(
            [
                "revision-table",
                *args,
                "--layout",
                "A-101",
                "--target",
                "4D",
                *rows,
                "--entry",
                *ENTRY.values(),
                "--output",
                str(preview),
            ]
        )
        == 0
    )
    assert main(["revision-table", *args, "--verify", str(preview)]) == 0
    assert "4 resolved" in capsys.readouterr().out
    digest = sha256(preview.read_bytes()).hexdigest()
    assert (
        main(
            [
                "issue-revision",
                *args,
                "--preview",
                str(preview),
                "--approve",
                digest,
                "--reviewer",
                "Operator",
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert main(["issue-revision", *args, "--verify", str(out)]) == 0
    assert main(["issue-revision", str(host), "--verify", str(out)]) == 2


def test_unused_definition_does_not_block_but_missing_insertion_does(tmp_path):
    doc = ezdxf.readfile(SHEET)
    source = tmp_path / "local.dxf"
    doc.add_xref_def("unused.dxf", "X")
    doc.saveas(source)
    assert review_table(source, ROW).destination == 2
    doc.modelspace().add_blockref("GONE", (5, 10))
    doc.saveas(source)
    assert review_table(source, ROW).destination is None


def test_complete_set_cannot_override_nonprinting_host_field(host, tmp_path):
    doc = ezdxf.readfile(host)
    doc.layers.new("Draft").dxf.plot = 0
    doc.entitydb["50"].dxf.layer = "Draft"
    doc.saveas(host)
    modified = tmp_path / "modified.zip"
    with ZipFile(COMBINED) as original, ZipFile(modified, "x") as changed:
        for name in original.namelist():
            changed.writestr(name, host.read_bytes() if name == host.name else original.read(name))
    archive = package(modified, tmp_path / "reviewed.zip")
    before = archive.read_bytes()
    out = tmp_path / "delivery"
    with pytest.raises(ReviewError, match="Layer Draft does not plot"):
        issue_revision(host, *approve(host, archive), out, drawing_set=archive)
    assert not out.exists() and archive.read_bytes() == before
