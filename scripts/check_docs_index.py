"""Check the CAD index against the shared document sequence, including nested reports."""

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "000-docs"
TEMPLATE = "000-AA-TMPL-after-action-report.md"
LEGACY = {
    "055-AT-SPEC-epic-cad-13-objective-intelligence.md",
    "055-TQ-AUDT-test-audit-report.md",
}
DOCUMENT = re.compile(r"([0-9]{3})-([A-Z]{2})-([A-Z]{3,4})-.+")


def check(root: Path) -> int:
    errors = []
    index = (root / "000-INDEX.md").read_text(encoding="utf-8")
    categories, _, timeline = index.partition("## Chronological Listing")
    links = re.findall(r"\]\(([^)]+)\)", index)
    for required in (TEMPLATE, "000-aars/"):
        if required not in links:
            errors.append(f"Missing index link to {required}")
    for target in links:
        path = root / target.split("#")[0]
        if not path.resolve().is_relative_to(root.resolve()) or not path.exists():
            errors.append(f"Broken index link to {target}")

    by_number = defaultdict(set)
    expected_rows = []
    entries = Counter(
        re.findall(r"^\| (\d{3}) \| ([A-Z]+) \| \[.*?\]\(([^)]+)\)", categories, re.M)
    )
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        name = path.relative_to(root).as_posix()
        match = DOCUMENT.fullmatch(path.name)
        if (
            name.startswith("000-aars/")
            and name != "000-aars/.gitkeep"
            and not re.fullmatch(
                r"000-aars/(?!000)\d{3}-AA-AACR-[a-z0-9]+(?:-[a-z0-9]+)*\.md", name
            )
        ):
            errors.append(f"Invalid report name {name}")
        if not match or match[1] == "000":
            if re.match(r"^(?!000)\d{3}", path.name):
                errors.append(f"Invalid numbered document {name}")
            continue
        number, category, kind = match.groups()
        by_number[number].add(name)
        expected_rows.append((number, category, kind))
        entries[number, kind, name] -= 1

    for number, names in sorted(by_number.items()):
        if names == LEGACY:
            print("Historical duplicate 055 retained:", ", ".join(sorted(names)))
        elif len(names) > 1:
            errors.append(f"Duplicate {number}: {', '.join(sorted(names))}")
    for (_, _, name), delta in entries.items():
        if delta:
            errors.append(f"Category listing mismatch for {name}")
    rows = re.findall(r"^\| (\d{3}) \| ([A-Z]{2}) \| ([A-Z]+) \|", timeline, re.M)
    if rows != sorted(expected_rows):
        errors.append("Chronological listing must include every document once in sequence")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    highest = max(by_number, default="000")
    print(f"{len(rows)} documents, {len(links)} index links. Highest number {highest}.")
    return 0


if __name__ == "__main__":
    sys.exit(check(ROOT))
