#!/usr/bin/env python3
"""Check distribution contents against the checkout used for the build."""

from __future__ import annotations

import argparse
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

GENERATED_FRONTEND_PATHS = (
    "/web/frontend/node_modules/",
    "/web/frontend/dist/",
)
WORKSTATION_NAMES = {".beads", ".beads-credential-key", ".import_linter_cache", ".env", "uv.lock"}
DRAWINGS = (
    "examples/office/issued.dxf",
    "examples/office/addendum.dxf",
    "examples/slab/slab.pdf",
    "examples/slab/addendum.pdf",
    "bim/examples/beam.ifc",
    "bim/examples/clear.ifc",
    "bim/examples/duct.ifc",
)


def find_forbidden_members(names: list[str]) -> list[str]:
    """Return archive paths excluded from the shipped package."""
    forbidden = []
    for name in names:
        local_state = any(
            part in WORKSTATION_NAMES or (part.startswith(".env.") and part != ".env.example")
            for part in PurePosixPath(name).parts
        )
        if local_state or any(path in f"/{name.rstrip('/')}/" for path in GENERATED_FRONTEND_PATHS):
            forbidden.append(name)
    return forbidden


def verify_archive(path: Path, root: Path) -> list[str]:
    """Require the shipped examples and the source build's own ignore rules."""
    failures = []
    package = root / "src" / "cad_dxf_agent"
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            for drawing in DRAWINGS:
                name = f"cad_dxf_agent/{drawing}"
                if names.count(name) != 1 or archive.read(name) != (package / drawing).read_bytes():
                    failures.append(f"missing, duplicate or changed drawing: {name}")
    else:
        prefix = path.name.removesuffix(".tar.gz")
        required = [f"src/cad_dxf_agent/{drawing}" for drawing in DRAWINGS]
        with tarfile.open(path, "r:gz") as source:
            names = source.getnames()
            for relative in [".gitignore", ".hgignore", *required]:
                name = f"{prefix}/{relative}"
                if names.count(name) != 1 or not source.getmember(name).isfile():
                    failures.append(f"expected one regular file: {name}")
                    continue
                member = source.extractfile(name)
                if member is None or member.read() != (root / relative).read_bytes():
                    failures.append(f"differs from checkout: {name}")

    forbidden = find_forbidden_members(names)
    if forbidden:
        failures.append(f"{len(forbidden)} excluded members ({', '.join(forbidden[:3])})")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dist_dir", nargs="?", type=Path, default=Path("dist"))
    args = parser.parse_args()

    archives = sorted(args.dist_dir.glob("*.whl")) + sorted(args.dist_dir.glob("*.tar.gz"))
    if not archives:
        parser.error(f"no wheel or source archive found in {args.dist_dir}")

    failures: list[str] = []
    for archive in archives:
        for failure in verify_archive(archive, Path(__file__).resolve().parents[1]):
            failures.append(f"{archive}: {failure}")

    if failures:
        for failure in failures:
            print(f"ERROR: {failure}")
        return 1

    print(f"Distribution manifests clean: {len(archives)} archive(s) checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
