"""Inventory revision smoke cases or verify an operator-supplied benchmark manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, NamedTuple

from ezdxf.lldxf.validator import is_binary_dxf_file, is_dxf_file
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

ROOT = Path(__file__).resolve().parents[1]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Format = Literal["native-dxf", "vector-pdf", "scanned-pdf", "mixed-pdf"]
Feature = Literal["mixed-scales", "renamed-sheets", "unchanged-control"]
REQUIRED_COVERAGE = {
    "native-dxf",
    "vector-pdf",
    "scanned-pdf",
    "mixed-scales",
    "renamed-sheets",
    "unchanged-control",
}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Artifact(Record):
    path: Text
    sha256: Digest | None = None


class Drawing(Artifact):
    format: Format


class Review(Artifact):
    reviewer: Text


class Pair(Record):
    id: Text
    provenance: Text
    before: Drawing
    after: Drawing
    features: list[Feature] = Field(default_factory=list)
    reviews: list[Review] = Field(default_factory=list)
    reconciled: Artifact | None = None


class Project(Record):
    id: Text
    split: Literal["tuning", "blind"]
    permission: Artifact | None = None
    pairs: list[Pair] = Field(min_length=1)


class Manifest(Record):
    version: Literal[1]
    projects: list[Project]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unique_fields(fields: list[tuple[str, object]]) -> dict:
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("manifest contains a repeated JSON field")
    return result


def smoke_inventory(*, include_ifc: bool = False) -> dict:
    fixtures = ROOT / "tests/fixtures/revision"
    rows = []
    paired: set[Path] = set()
    for before in sorted(fixtures.rglob("master.dxf")):
        folder = before.parent
        paired.update((before, folder / "revision.dxf"))
        seed = folder / "SEED_LICENSE.md"
        rows.append(
            {
                "id": folder.relative_to(fixtures).as_posix(),
                "kind": "upstream-seeded fixture" if seed.exists() else "synthetic fixture",
                "before_sha256": digest(before),
                "after_sha256": digest(folder / "revision.dxf"),
                "golden_sha256": digest(folder / "expected.json"),
                "attribution": str(seed.relative_to(ROOT)) if seed.exists() else None,
            }
        )
    demo = ROOT / "src/cad_dxf_agent/examples/office"
    rows.append(
        {
            "id": "packaged-office",
            "kind": "walkthrough",
            "before_sha256": digest(demo / "issued.dxf"),
            "after_sha256": digest(demo / "addendum.dxf"),
            "attribution": str((demo / "README.md").relative_to(ROOT)),
        }
    )
    paired.update((demo / "issued.dxf", demo / "addendum.dxf"))
    patterns = [":(icase)*.dxf", ":(icase)*.pdf"]
    if include_ifc:
        patterns.append(":(icase)*.ifc")
    tracked = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z", "--", *patterns],
        check=True,
        capture_output=True,
    ).stdout
    drawings = {ROOT / os.fsdecode(raw) for raw in tracked.split(b"\0") if raw}
    drawings.update((ROOT / "tests/fixtures/e2e_sourced").glob("*.dxf"))
    standalone = [
        {"path": path.relative_to(ROOT).as_posix(), "sha256": digest(path)}
        for path in sorted(drawings - paired)
    ]
    return {"cases": rows, "standalone_drawings": standalone}


class EvidenceFiles:
    """Check actual bytes, including mismatched pins, before assessing split overlap."""

    def __init__(self, directory: Path, smoke: dict, freeze_to: Path | None = None):
        self.directory = directory
        self.freeze_to = freeze_to
        self.hashes: dict[Path, str] = {}
        self.drawings = {
            row[key] for row in smoke["cases"] for key in ("before_sha256", "after_sha256")
        }
        self.drawings.update(row["sha256"] for row in smoke["standalone_drawings"])
        self.goldens = {row["golden_sha256"] for row in smoke["cases"] if "golden_sha256" in row}

    def verify(self, record: Artifact | None, role: str, errors: list[str]) -> Path | None:
        if record is None:
            errors.append(f"{role}: missing record")
            return None
        try:
            path = (self.directory / record.path).resolve()
            if not path.is_file() or not path.stat().st_size:
                errors.append(f"{role}: missing or empty file")
                return None
            if path not in self.hashes:
                self.hashes[path] = digest(path)
            if self.freeze_to:
                if record.sha256 is None:
                    record.sha256 = self.hashes[path]
                try:
                    record.path = os.path.relpath(path, self.freeze_to.parent.resolve())
                except ValueError:  # Windows paths on different drives
                    record.path = str(path)
            if record.sha256 is None:
                errors.append(f"{role}: missing SHA-256")
            elif self.hashes[path] != record.sha256:
                errors.append(f"{role}: SHA-256 mismatch")
            if isinstance(record, Drawing):
                if record.format == "native-dxf":
                    matches = is_binary_dxf_file(str(path)) or is_dxf_file(str(path))
                else:
                    with path.open("rb") as stream:
                        matches = b"%PDF-" in stream.read(1024)
                if not matches:
                    errors.append(f"{role}: file header differs from declared format")
        except (OSError, RuntimeError, ValueError):
            errors.append(f"{role}: cannot read file")
            return None
        return path

    def reviews(
        self, reviews: list[Review], reconciled: Artifact | None, errors: list[str]
    ) -> set[str]:
        reviewers = {r.reviewer.casefold() for r in reviews}
        if len(reviewers) < 2:
            errors.append("two distinct reviewers required")
        if len(reviewers) != len(reviews):
            errors.append("duplicate reviewer ID")
        observations = set()
        for index, review in enumerate(reviews, start=1):
            path = self.verify(review, f"review {index}", errors)
            if path is not None:
                actual = self.hashes[path]
                if actual in observations:
                    errors.append("reviewers reference the same observation file")
                observations.add(actual)
                if actual in self.goldens:
                    errors.append("review matches a generated smoke golden")
        labels = self.verify(reconciled, "reconciled labels", errors)
        if labels is not None:
            actual = self.hashes[labels]
            if actual in self.goldens:
                errors.append("reconciled labels match a generated smoke golden")
            if actual in observations:
                errors.append("reconciled labels repeat a reviewer observation")
            observations.add(actual)
        return observations


Key = tuple[str, str]


class RevisionIndex(NamedTuple):
    samples: dict[Key, tuple[Project, Pair]]
    issues: dict[Key, list[str]]
    drawings: dict[str, set[Key]]
    reviews: dict[Key, set[str]]


def inspect_revisions(manifest: Manifest, files: EvidenceFiles) -> RevisionIndex:
    issues: dict[Key, list[str]] = defaultdict(list)
    samples: dict[Key, tuple[Project, Pair]] = {}
    drawing_uses: dict[str, set[Key]] = defaultdict(set)
    reviews: dict[Key, set[str]] = {}
    pair_uses: dict[tuple[str, ...], list[Key]] = defaultdict(list)
    projects_seen: set[str] = set()

    for project in manifest.projects:
        if project.id.casefold() in projects_seen:
            raise ValueError("duplicate project ID; assign the entire project to one split")
        projects_seen.add(project.id.casefold())
        permission_errors: list[str] = []
        files.verify(project.permission, "permission", permission_errors)
        pair_ids: set[str] = set()
        for pair in project.pairs:
            key = (project.id, pair.id)
            if pair.id.casefold() in pair_ids:
                raise ValueError("duplicate pair ID within a project")
            pair_ids.add(pair.id.casefold())
            samples[key] = (project, pair)
            errors = issues[key]
            errors.extend(permission_errors)
            inputs = []
            for role, drawing in (("before", pair.before), ("after", pair.after)):
                path = files.verify(drawing, role, errors)
                if path is not None:
                    actual = files.hashes[path]
                    inputs.append(actual)
                    drawing_uses[actual].add(key)
                    if actual in files.drawings:
                        errors.append(f"{role}: matches a public smoke drawing")
            if len(inputs) == 2:
                pair_uses[tuple(sorted(inputs))].append(key)
                if inputs[0] == inputs[1] and "unchanged-control" not in pair.features:
                    errors.append("identical input files require the unchanged-control label")
            reviews[key] = files.reviews(pair.reviews, pair.reconciled, errors)

    for keys in drawing_uses.values():
        if len({samples[key][0].split for key in keys}) > 1:
            for key in keys:
                issues[key].append("drawing appears in both tuning and blind splits")
    for pair_keys in pair_uses.values():
        if len(pair_keys) > 1:
            for key in pair_keys:
                issues[key].append("duplicate drawing pair")

    return RevisionIndex(samples, issues, drawing_uses, reviews)


def audit(manifest: Manifest, directory: Path, smoke: dict, freeze_to: Path | None = None) -> dict:
    index = inspect_revisions(manifest, EvidenceFiles(directory, smoke, freeze_to))
    return revision_report(index.samples, index.issues)


def revision_report(samples: dict[Key, tuple[Project, Pair]], issues: dict[Key, list[str]]) -> dict:
    eligible = [value for key, value in samples.items() if not issues[key]]
    splits = Counter(project.split for project, _ in eligible)
    project_count = len({project.id for project, _ in eligible})
    coverage = {tag for _, p in eligible for tag in (p.before.format, p.after.format, *p.features)}
    gaps = {
        "pairs": max(0, 30 - len(eligible)),
        "projects": max(0, 6 - project_count),
        "blind_pairs": max(0, 10 - splits["blind"]),
        "coverage": sorted(REQUIRED_COVERAGE - coverage),
    }
    findings = [
        {"project": k[0], "pair": k[1], "issues": sorted(set(v))}
        for k, v in sorted(issues.items())
        if v
    ]
    return {
        "status": "incomplete" if findings or any(gaps.values()) else "verified",
        "submitted_pairs": len(samples),
        "eligible_pairs": len(eligible),
        "eligible_projects": project_count,
        "pairs_by_split": {split: splits[split] for split in ("tuning", "blind")},
        "declared_coverage": sorted(coverage),
        "remaining": gaps,
        "findings": findings,
    }


def freeze(manifest: Record, destination: Path) -> str:
    data = (manifest.model_dump_json(indent=2) + "\n").encode()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        staged = Path(staging) / "manifest.json"
        staged.write_bytes(data)
        staged.chmod(0o600)
        # Publish only complete bytes and keep any existing or concurrently created file.
        os.link(staged, destination)
    return hashlib.sha256(data).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--smoke", action="store_true", help="inventory the public regression inputs")
    mode.add_argument("--manifest", type=Path, help="check a private corpus manifest")
    pin = parser.add_mutually_exclusive_group()
    pin.add_argument("--expect-manifest-sha256", help="verify a previously frozen manifest")
    pin.add_argument("--freeze-to", type=Path, help="pin draft inputs in a new private manifest")
    args = parser.parse_args(argv)
    if args.smoke and (args.expect_manifest_sha256 is not None or args.freeze_to):
        parser.error("freezing or checking a manifest hash requires --manifest")
    try:
        smoke = smoke_inventory()
        if args.smoke:
            report = {"status": "smoke", "independent_benchmark_pairs": 0, **smoke}
        else:
            raw = args.manifest.read_bytes()
            actual = hashlib.sha256(raw).hexdigest()
            if args.expect_manifest_sha256 is not None and actual != args.expect_manifest_sha256:
                raise ValueError("manifest differs from the frozen SHA-256")
            manifest = Manifest.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
            report = audit(manifest, args.manifest.parent, smoke, args.freeze_to)
            report["manifest_sha256"] = actual
            if args.freeze_to and not report["findings"]:
                report["frozen_sha256"] = freeze(manifest, args.freeze_to)
    except ValidationError as exc:
        problems = [{"field": list(e["loc"]), "type": e["type"]} for e in exc.errors()]
        report = {"status": "invalid", "errors": problems}
    except subprocess.CalledProcessError:
        report = {
            "status": "invalid",
            "error": "cannot inventory tracked drawings in this checkout",
        }
    except FileExistsError:
        report = {"status": "invalid", "error": "frozen manifest destination already exists"}
    except OSError:
        report = {"status": "invalid", "error": "could not read corpus inputs or publish manifest"}
    except ValueError as exc:
        report = {"status": "invalid", "error": str(exc)}
    print(json.dumps(report, indent=2))
    return {"invalid": 2, "incomplete": 1}.get(str(report["status"]), 0)


if __name__ == "__main__":
    raise SystemExit(main())
