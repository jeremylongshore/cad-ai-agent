"""Prove index validation on copies without changing any historical records."""

import re

import pytest
from scripts.check_docs_index import ROOT, check


@pytest.fixture
def docs(tmp_path):
    # Recreate only the inventory. No private drawing bytes belong in test copies.
    index = (ROOT / "000-INDEX.md").read_text(encoding="utf-8")
    (tmp_path / "000-INDEX.md").write_text(index, encoding="utf-8")
    for link in re.findall(r"\]\(([^)]+)\)", index):
        path = tmp_path / link
        assert path.resolve().is_relative_to(tmp_path)
        if link.endswith("/"):
            path.mkdir(exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    return tmp_path


def test_real_inventory_and_legacy_pair(capsys):
    assert check(ROOT) == 0
    assert "Historical duplicate 055" in capsys.readouterr().out


@pytest.mark.parametrize("number", ["055", "080"])
def test_new_report_cannot_reuse_a_root_number(docs, number, capsys):
    (docs / "000-aars" / f"{number}-AA-AACR-review.md").touch()
    assert check(docs) == 1
    assert f"Duplicate {number}" in capsys.readouterr().err


def test_broken_link(docs, capsys):
    (docs / "000-AA-TMPL-after-action-report.md").unlink()
    assert check(docs) == 1
    assert "Broken index link" in capsys.readouterr().err


def test_nested_report_must_appear_in_both_sections(docs, capsys):
    report = "000-aars/999-AA-AACR-review.md"
    (docs / report).touch()
    assert check(docs) == 1
    errors = capsys.readouterr().err
    assert "Category listing mismatch" in errors
    assert "Chronological listing" in errors
    index = docs / "000-INDEX.md"
    text = (
        index.read_text(encoding="utf-8")
        .replace(
            "## Chronological Listing",
            f"| 999 | AACR | [Review]({report}) |\n\n## Chronological Listing",
        )
        .replace("## Quick Reference", "| 999 | AA | AACR | Review |\n\n## Quick Reference")
    )
    index.write_text(text, encoding="utf-8")
    assert check(docs) == 0
