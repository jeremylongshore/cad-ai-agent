"""Inventory the uncompressed members of a review delivery, independent of ZIP metadata."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Literal, NamedTuple
from zipfile import ZipFile

from .. import __version__
from ..models.coordination import Artifact

MANIFEST = "manifest.json"
MAX_MANIFEST = 64 * 1024
PacketKind = Literal["dxf-review", "pdf-change", "estimate", "engineering"]


class Member(NamedTuple):
    role: str
    media_type: str
    sources: tuple[str, ...] = ()


class PacketArtifact(Artifact):
    sources: tuple[str, ...]


def _inventory(kind: PacketKind, names: list[str]) -> dict[str, Member]:
    items = {"README.txt": Member("guide", "text/plain")}
    if kind == "dxf-review":
        sources = ("before.dxf", "after.dxf")
        items["before.dxf"] = Member("before", "image/vnd.dxf")
        items["after.dxf"] = Member("after", "image/vnd.dxf")
        items["review.json"] = Member("review", "application/json", sources)
        items["quantities.csv"] = Member("spreadsheet", "text/csv", sources)
        items["quantities.html"] = Member("table", "text/html", sources)
        items["changes.pdf"] = Member("highlights", "application/pdf", sources)
    elif kind == "engineering":
        inputs = ["rules.json"]
        items["rules.json"] = Member("project rules", "application/json")
        if "source.dxf" in names:
            items["source.dxf"] = Member("drawing", "image/vnd.dxf")
            items["selection.json"] = Member("selection", "application/json", ("source.dxf",))
            inputs.extend(["source.dxf", "selection.json"])
        else:
            items["source.pdf"] = Member("drawing", "application/pdf")
            items["calibration.json"] = Member("calibration", "application/json", ("source.pdf",))
            items["trace.json"] = Member(
                "trace", "application/json", ("source.pdf", "calibration.json")
            )
            inputs.extend(["source.pdf", "calibration.json", "trace.json"])
        items["findings.json"] = Member("findings", "application/json", tuple(inputs))
        items["overlay.html"] = Member("overlay", "text/html", (*inputs, "findings.json"))
    elif kind == "estimate":
        items["before.dxf"] = Member("before", "image/vnd.dxf")
        items["after.dxf"] = Member("after", "image/vnd.dxf")
        sources = ("before.dxf", "after.dxf")
        items["estimate.json"] = Member("estimate", "application/json", sources)
        ooxml = "application/vnd.openxmlformats-officedocument."
        evidence = ("estimate.json", *sources)
        items["estimate.xlsx"] = Member("workbook", ooxml + "spreadsheetml.sheet", evidence)
        items["memo.docx"] = Member("memo", ooxml + "wordprocessingml.document", evidence)
        items["changes.pdf"] = Member("highlights", "application/pdf", evidence)
    elif kind == "pdf-change":
        inputs = []
        for side in ("before", "after"):
            drawings = [name for name in names if name.startswith(f"{side}/source/")]
            if len(drawings) != 1 or not drawings[0].lower().endswith(".pdf"):
                raise ValueError(f"Expected one {side} PDF in the packet manifest")
            drawing = drawings[0]
            calibration = f"{side}/calibration.json"
            inputs.extend([drawing, calibration])
            items[drawing] = Member(side, "application/pdf")
            items[calibration] = Member("calibration", "application/json", (drawing,))
            items[f"{side}/marked.pdf"] = Member(
                "highlights", "application/pdf", (drawing, calibration)
            )
        items["change.json"] = Member("comparison", "application/json", tuple(inputs))
        items["change.csv"] = Member("spreadsheet", "text/csv", tuple(inputs))
    else:
        raise ValueError("Unsupported packet kind")
    return items


def manifest_bytes(
    archive: ZipFile,
    kind: PacketKind,
    *,
    generator: str = f"cad-dxf-agent/{__version__}",
    max_member_bytes: int | None = None,
) -> bytes:
    """Rebuild from actual bytes and the operation's inventory, never the sender's member list."""
    names = archive.namelist()
    layout = _inventory(kind, names)
    if len(set(names)) != len(names) or set(names) - {MANIFEST} != layout.keys():
        raise ValueError("Duplicate, missing or unexpected packet manifest member")
    if any(info.orig_filename != info.filename for info in archive.infolist()):
        raise ValueError("Invalid packet manifest member name")
    artifacts = []
    for name, (role, media, sources) in sorted(layout.items()):
        length = archive.getinfo(name).file_size
        if max_member_bytes is not None and length > max_member_bytes:
            raise ValueError(
                f"Quantity packet member {name} exceeds the {max_member_bytes}-byte limit"
            )
        digest = hashlib.sha256()
        observed = 0
        with archive.open(name) as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
                observed += len(chunk)
        if observed != length:
            raise ValueError("Incomplete packet member")
        artifacts.append(
            PacketArtifact(
                role=role,
                media_type=media,
                sha256=digest.hexdigest(),
                byte_length=length,
                generator=generator,
                member=name,
                sources=sources,
            ).model_dump()
        )
    # V1 uses canonical UTF-8 JSON so duplicate fields and ambiguous encodings fail closed.
    data = {"schema_version": 1, "kind": kind, "artifacts": artifacts}
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def verify_manifest(
    archive: ZipFile, kind: PacketKind, *, required: bool, max_member_bytes: int | None
) -> None:
    if MANIFEST not in archive.namelist():
        if required:
            raise ValueError("This delivery requires manifest.json")
        return
    if archive.getinfo(MANIFEST).file_size > MAX_MANIFEST:
        raise ValueError("Packet manifest exceeds 64 KiB")
    raw = archive.read(MANIFEST)
    try:
        document = json.loads(raw)
        if document["schema_version"] != 1 or document["kind"] != kind:
            raise ValueError
        generator = document["artifacts"][0]["generator"]
        if not isinstance(generator, str) or not re.fullmatch(
            r"cad-dxf-agent/[0-9][A-Za-z0-9.+-]{0,63}", generator
        ):
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ValueError("Invalid packet manifest") from exc
    expected = manifest_bytes(archive, kind, generator=generator, max_member_bytes=max_member_bytes)
    if raw != expected:
        raise ValueError("Packet manifest differs from the expected v1 inventory or file contents")
