"""Publish and read the files belonging to a single revision apply."""

import hashlib
import json
import re
import shutil
from contextlib import ExitStack
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from cad_dxf_agent.models.comparison_schema import ApplyResult

from .session import RevisionApplyAttempt, Session


def discard_bundle(session: Session) -> None:
    previous = session.bundle_dir
    session.bundle_dir = None
    session.bundle_sha256 = None
    session.apply_result = None
    if (
        previous
        and previous.parent == session.original_path.parent
        and previous.name.startswith("revision-bundle-")
    ):
        shutil.rmtree(previous, ignore_errors=True)


def reset_review(session: Session) -> None:
    discard_bundle(session)
    session.revision_comparison_token = None
    session.last_revision_decision = None
    session.revision_review_token = None
    session.revision_ops = None
    session.approval_set = None
    session.comparison_result = None
    session.comparison_changelog = None
    session.diff_overlay_path = None
    session.diff_overlay_render = None


def seal_archive(directory: Path) -> None:
    """The caller exclusively owns this fresh export directory."""
    members = tuple(directory.iterdir())
    with ZipFile(directory / "revision_bundle.zip", "x", ZIP_DEFLATED) as archive:
        for member in sorted(members):
            archive.write(member, member.name)


def open_archive(
    directory: Path, master: Path, revision: Path | None, expected_sha256: str | None = None
) -> tuple[str, BinaryIO]:
    archive_path = directory / "revision_bundle.zip"
    if directory.name.startswith("revision-bundle-"):
        stream = archive_path.open("rb")
        try:
            if expected_sha256 is not None:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
                    raise ValueError("The verified archive changed.")
                stream.seek(0)
            with ZipFile(stream) as archive:
                run_id = json.loads(archive.read("run_metadata.json"))["run_id"]
            stream.seek(0)
            return run_id, stream
        except BaseException:
            stream.close()
            raise

    # Older sessions reused a single directory. Only matching receipts and the
    # receipt's run-specific drawing can be attributed to the published run.
    metadata = json.loads((directory / "run_metadata.json").read_text(encoding="utf-8"))
    receipt = ApplyResult.model_validate_json((directory / "apply_result.json").read_bytes())
    run_id = metadata["run_id"]
    if (
        receipt.run_id != run_id
        or not re.fullmatch(r"[0-9a-f]{8}", run_id)
        or receipt.success_count != metadata["success_count"]
        or receipt.failure_count != metadata["failure_count"]
    ):
        raise ValueError("Inconsistent revision receipts")
    if revision is None:
        raise ValueError("Missing revision for legacy receipts")
    for path, role in ((master, "master"), (revision, "revision")):
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != metadata[f"{role}_hash"]:
                raise ValueError("Sources no longer match the legacy run")
    members = ["run_metadata.json", "apply_result.json"]
    if not metadata["failure_count"]:
        members.append(f"master.updated.{run_id}.dxf")
    elif metadata.get("apply_outcome") == "partial":
        members.append(f"master.partial.{run_id}.dxf")
    with ExitStack() as cleanup:
        recovered = cleanup.enter_context(SpooledTemporaryFile(max_size=1024 * 1024))
        with ZipFile(recovered, "w", ZIP_DEFLATED) as archive:
            for name in members:
                archive.write(directory / name, name)
        recovered.seek(0)
        cleanup.pop_all()  # The streaming response now owns the open archive.
        return run_id, recovered


class RevisionApplyConflictError(ValueError):
    """A replay cannot safely return or publish a result for this intent."""


# Compatibility with callers that import the original exception name.
RevisionApplyConflict = RevisionApplyConflictError


def apply_attempt(session: Session, key: str) -> RevisionApplyAttempt:
    """Reserve a new intent, or validate the prior intent and its sealed delivery."""
    token = session.revision_review_token
    if token is None:
        raise RevisionApplyConflictError("Compare and review the drawings before applying.")
    attempt = session.revision_apply_attempts.get(key)
    if attempt is None:
        attempt = RevisionApplyAttempt(token, session.bundle_dir)
        session.revision_apply_attempts[key] = attempt
        return attempt
    if attempt.review_token != token:
        raise RevisionApplyConflictError("The revision review changed. Review the current changes.")
    if attempt.response is None:
        if attempt.previous_bundle != session.bundle_dir:
            raise RevisionApplyConflictError("A newer Apply superseded this request.")
        return attempt
    if not session.bundle_dir or str(session.bundle_dir) != attempt.response["bundle_dir"]:
        raise RevisionApplyConflictError(
            "A newer Apply superseded this run. Review the current run."
        )
    try:
        run_id, stream = open_archive(
            session.bundle_dir, session.original_path, session.revision_path, session.bundle_sha256
        )
        stream.close()
        if run_id != attempt.response["run_id"]:
            raise ValueError("Unexpected published run")
    except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
        raise RevisionApplyConflictError(
            "The verified bundle is unavailable. Start a new Apply."
        ) from exc
    return attempt
