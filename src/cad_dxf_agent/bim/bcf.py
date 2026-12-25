"""BCF XML 2.1 issues derived only from a complete, confirmed solid check."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
import zlib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from .. import __version__
from ..core.packet_manifest import PacketArtifact
from .solids import Finding, SolidReport, pair_key

REPORT = "Documents/solids.json"
MANIFEST = "Documents/manifest.json"
VERSION = b'<Version VersionId="2.1"><DetailedVersion>2.1</DetailedVersion></Version>'
MAX_ISSUES = 2000
MAX_INVENTORY_BYTES = 4 * 1024**2


def _guid(identity: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "urn:cad-dxf-agent:bcf:" + identity))


def _vector(camera: Element, key: str, values: tuple[float, ...]) -> None:
    node = SubElement(camera, key)
    for axis, value in zip("XYZ", values, strict=True):
        SubElement(node, axis).text = str(value)


def _view(finding: Finding) -> tuple[str, bytes]:
    if finding.evidence is None:
        raise ValueError("A BCF viewpoint requires measured witnesses")
    a, b = finding.evidence.witnesses_m
    target = tuple((x + y) / 2 for x, y in zip(a, b, strict=True))
    # Look obliquely down at the gap midpoint or common surface witness, in Z-up metres.
    offset = (1, -1, 1)
    distance = max(2.0, 2.5 * finding.evidence.gap_m)
    eye = tuple(x + distance * n for x, n in zip(target, offset, strict=True))
    root = Element("VisualizationInfo")
    components = SubElement(root, "Components")
    selection = SubElement(components, "Selection")
    for guid in sorted([finding.reference.global_id, finding.moving.global_id]):
        SubElement(selection, "Component", IfcGuid=guid)
    SubElement(components, "Visibility", DefaultVisibility="true")
    camera = SubElement(root, "PerspectiveCamera")
    _vector(camera, "CameraViewPoint", eye)
    _vector(camera, "CameraDirection", tuple(-n / math.sqrt(3) for n in offset))
    _vector(camera, "CameraUpVector", tuple(n / math.sqrt(6) for n in (-1, 1, 2)))
    SubElement(camera, "FieldOfView").text = "50"
    # Viewpoints are immutable. A different camera must receive a new identifier.
    view = _guid(finding.pair_id + ":" + hashlib.sha256(tostring(root)).hexdigest())
    root.set("Guid", view)
    return view, tostring(root, encoding="utf-8", xml_declaration=True)


def _markup(report: SolidReport, item: Finding, topic: str, view: str, created: str) -> bytes:
    root = Element("Markup")
    header = SubElement(root, "Header")
    for model in (report.reference, report.moving):
        file = SubElement(header, "File", IfcProject=model.project.global_id, isExternal="true")
        SubElement(file, "Reference").text = "urn:sha256:" + model.source_sha256
    issue = SubElement(root, "Topic", Guid=topic, TopicType="Clash", TopicStatus="Open")
    SubElement(
        issue, "Title"
    ).text = f"{item.kind.title()} · {item.reference.global_id} / {item.moving.global_id}"
    SubElement(issue, "CreationDate").text = created
    SubElement(issue, "CreationAuthor").text = "cad-dxf-agent"
    evidence = item.evidence
    if evidence is None:
        raise ValueError("Missing solid evidence")
    policy = report.policy
    SubElement(issue, "Description").text = (
        f"Common volume {evidence.common_m3:.12g} m³. Gap {evidence.gap_m:.12g} m. "
        f"Required clearance {policy.clearance_m:g} m. Contact tolerance {policy.contact_m:g} m. "
        f"Touch policy {policy.touch_policy}. Pair {item.pair_id}. "
        f"Reference frame {report.alignment_id}. Apply the recorded placement before viewing."
    )
    for path, description in (
        (REPORT, "Solid measurements and placement"),
        (MANIFEST, "File inventory"),
    ):
        link = SubElement(issue, "DocumentReference", isExternal="false")
        SubElement(link, "ReferencedDocument").text = "../" + path
        SubElement(link, "Description").text = description
    viewpoint = SubElement(root, "Viewpoints", Guid=view)
    SubElement(viewpoint, "Viewpoint").text = "viewpoint.bcfv"
    return bytes(tostring(root, encoding="utf-8", xml_declaration=True))


def bcf_members(report: SolidReport, created: str | None = None) -> dict[str, bytes]:
    if (
        report.status != "complete"
        or not report.alignment_confirmed
        or not report.alignment_id
        or report.moving_to_reference_m is None
        or report.exclusions
        or report.reasons
        or report.pruned_pairs is None
        or report.pruned_pairs + len(report.results) != report.eligible_pairs
        or any(row.violation is None for row in report.results)
    ):
        raise ValueError("BCF requires a complete, confirmed solid check. Review the JSON first")
    findings = [row for row in report.results if row.violation]
    if len(findings) != report.violation_count or len(findings) > MAX_ISSUES:
        raise ValueError("Invalid or excessive BCF issue count. Narrow the class filter")
    models = report.reference, report.moving
    locators = [{row.source for row in model.elements} for model in models]
    identities = Counter(row.source.global_id for model in models for row in model.elements)
    sources = tuple("urn:sha256:" + model.source_sha256 for model in models)
    created = created or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {"bcf.version": VERSION, REPORT: (report.model_dump_json() + "\n").encode()}
    topics = {}
    for item in findings:
        if item.pair_id != pair_key(item.reference, item.moving) or item.pair_id in topics:
            raise ValueError("Invalid or duplicate BCF pair")
        for source, available in zip((item.reference, item.moving), locators, strict=True):
            if source not in available or identities[source.global_id] != 1:
                raise ValueError("BCF selection needs an unambiguous GlobalId in both models")
        topic = _guid(item.pair_id)
        view, camera = _view(item)
        topics[item.pair_id] = {"topic": topic, "viewpoint": view}
        payload[f"{topic}/markup.bcf"] = _markup(report, item, topic, view, created)
        payload[f"{topic}/viewpoint.bcfv"] = camera
    artifacts = []
    for name, data in sorted(payload.items()):
        role = {"bcf.version": "version", REPORT: "measurements"}.get(name)
        artifacts.append(
            PacketArtifact(
                member=name,
                role=role or ("viewpoint" if name.endswith(".bcfv") else "topic"),
                media_type="application/json" if name == REPORT else "application/xml",
                generator=f"cad-dxf-agent/{__version__}",
                byte_length=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                sources=sources,
            ).model_dump()
        )
    manifest = dict(
        schema_version=1, kind="ifc-bcf", created=created, topics=topics, artifacts=artifacts
    )
    payload[MANIFEST] = (
        json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    return payload


def verify_bcf(path: Path, report: SolidReport) -> None:
    """Reproduce our original delivery. Only ZIP metadata and creation time may differ."""
    try:
        with ZipFile(path) as archive:
            info = archive.getinfo(MANIFEST)
            if info.file_size > MAX_INVENTORY_BYTES or info.compress_type not in (
                ZIP_STORED,
                ZIP_DEFLATED,
            ):
                raise ValueError("Unsupported BCF inventory")
            created = json.loads(archive.read(info))["created"]
            datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
            expected = bcf_members(report, created)
            names = archive.namelist()
            folders = {name.split("/")[0] + "/" for name in expected if "/" in name}
            if len(set(names)) != len(names) or set(names) - folders != expected.keys():
                raise ValueError("Duplicate, missing or unexpected BCF member")
            for entry in archive.infolist():
                data = expected.get(entry.filename, b"")
                if (
                    entry.orig_filename != entry.filename
                    or entry.file_size != len(data)
                    or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or archive.read(entry) != data
                ):
                    raise ValueError("BCF delivery differs from the recomputed solid check")
    except (BadZipFile, KeyError, TypeError, RuntimeError, EOFError, zlib.error) as exc:
        raise ValueError("Cannot verify BCF delivery") from exc
