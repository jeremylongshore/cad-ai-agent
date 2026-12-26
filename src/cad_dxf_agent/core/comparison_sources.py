"""Identify the DXF pair used to produce a revision comparison."""

from pathlib import Path

from .plan_converter import drawing_digest


class ComparisonSourceChangedError(ValueError):
    """The reviewed drawing bytes are no longer available at the source paths."""


def source_hash(path: str | Path, expected: str | None = None) -> str:
    """Fingerprint one input and, if supplied, check its reviewed digest."""
    try:
        current = drawing_digest(path)
    except OSError as exc:
        if expected is None:
            raise
        raise ComparisonSourceChangedError(
            "A source drawing is unavailable. Restore access, then compare the drawings again."
        ) from exc
    if expected is not None and current != expected:
        raise ComparisonSourceChangedError(
            "A source drawing changed since comparison. Compare the drawings again."
        )
    return current


def source_hashes(
    master: str | Path, revision: str | Path, expected: tuple[str, str] | None = None
) -> tuple[str, str]:
    """Return the fingerprints in master, revision order."""
    master_hash, revision_hash = expected or (None, None)
    return source_hash(master, master_hash), source_hash(revision, revision_hash)
