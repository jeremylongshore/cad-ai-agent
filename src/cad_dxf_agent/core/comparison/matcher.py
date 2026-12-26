"""Entity matching — fingerprint hash + confidence-scored matching."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict

from ezdxf.math import arc_angle_span_deg

from ...models.cad_schema import Point2D
from ...models.comparison_schema import (
    ComparisonConfig,
    GeometrySnapshot,
    MatchExplanation,
    MatchMethod,
    MatchResult,
    ScoredMatch,
)
from ...otel import get_tracer
from .annotation_width import annotation_width
from .annotations import mtext_format_key
from .ellipse import ellipse_fingerprint
from .polyline import active_segments
from .scorer import find_candidates, score_match

tracer = get_tracer(__name__)


def match_entities(
    master_snaps: list[GeometrySnapshot],
    revision_snaps: list[GeometrySnapshot],
    config: ComparisonConfig | None = None,
) -> MatchResult:
    """Match entities between master and revision snapshots.

    Step 1: Exact fingerprint matching (O(n) hash lookup).
    Step 2: Greedy nearest-neighbor on centroids for leftovers.

    Args:
        master_snaps: Snapshots from the master DXF.
        revision_snaps: Snapshots from the revision DXF.
        config: Comparison configuration (tolerance, etc.).

    Returns:
        MatchResult with paired, master-only, and revision-only lists.
    """
    with tracer.start_as_current_span("cad.compare.match_entities") as span:
        span.set_attribute("cad.compare.master_count", len(master_snaps))
        span.set_attribute("cad.compare.revision_count", len(revision_snaps))

        config = config or ComparisonConfig()

        pairs: list[ScoredMatch] = []

        # --- Step 1: Fingerprint hash matching ---
        revision_by_fp: dict[str, list[GeometrySnapshot]] = defaultdict(list)
        for snap in revision_snaps:
            fp = _fingerprint(snap)
            revision_by_fp[fp].append(snap)

        unmatched_master: list[GeometrySnapshot] = []

        for m_snap in master_snaps:
            fp = _fingerprint(m_snap)
            candidates = revision_by_fp.get(fp)
            if candidates:
                r_snap = candidates.pop(0)
                if not candidates:
                    del revision_by_fp[fp]
                pairs.append(
                    ScoredMatch(
                        master=m_snap,
                        revision=r_snap,
                        confidence=1.0,
                        method=MatchMethod.fingerprint,
                    )
                )
            else:
                unmatched_master.append(m_snap)

        # Collect unmatched revision snapshots
        unmatched_revision: list[GeometrySnapshot] = []
        for remaining in revision_by_fp.values():
            unmatched_revision.extend(remaining)

        # --- Step 2: Confidence-scored matching on unmatched ---
        if unmatched_master and unmatched_revision:
            scored_pairs, still_master, still_revision = _scored_matching(
                unmatched_master, unmatched_revision, config.match_search_radius
            )
            pairs.extend(scored_pairs)
            unmatched_master = still_master
            unmatched_revision = still_revision

        span.set_attribute("cad.compare.pairs_matched", len(pairs))
        span.set_attribute("cad.compare.master_unmatched", len(unmatched_master))
        span.set_attribute("cad.compare.revision_unmatched", len(unmatched_revision))

        return MatchResult(
            pairs=pairs,
            master_only=unmatched_master,
            revision_only=unmatched_revision,
        )


def _fingerprint(snap: GeometrySnapshot) -> str:
    """Compute a deterministic fingerprint for exact matching.

    Includes: entity_type, layer, rounded points, text, block_name.
    Points are kept in original order for order-dependent shapes (LWPOLYLINE,
    SPLINE, POLYLINE, LEADER, HATCH) and sorted only for LINE where
    start/end are interchangeable.
    """
    # String hashing distinguishes -0.0 from 0.0, even though the coordinates coincide.
    rounded_pts = [
        (
            round(p.x, 4) or 0.0,
            round(p.y, 4) or 0.0,
            (round(p.z, 4) or 0.0) if p.z is not None else None,
        )
        for p in snap.points
    ]
    # Only sort for LINE — start/end order is arbitrary.
    # For LWPOLYLINE, SPLINE, etc., vertex order defines the shape.
    if snap.entity_type.value == "LINE":
        rounded_pts = sorted(rounded_pts)

    # Include block ATTRIB text so attribute changes break the fingerprint
    attrib_str = ""
    if "attribs" in snap.attributes:
        attrib_str = str(sorted(snap.attributes["attribs"].items()))

    parts = [
        snap.entity_type.value,
        snap.layer,
        str(rounded_pts),
        snap.text_content or "",
        snap.matching_block_name or "",
        attrib_str,
    ]
    if snap.text_geometry and snap.text_geometry.height is not None:
        parts.append(f"height={snap.text_geometry.height:.12g}")
    if record := snap.attributes.get("annotation"):
        width = annotation_width(snap.entity_type.value, record)
        parts.append(
            str([format(v, ".12g") if isinstance(v, (float, int)) else v for v in width.values()])
        )
        if snap.entity_type.value == "MTEXT":
            parts.append(json.dumps(mtext_format_key(record)))
    if appearance := snap.attributes.get("appearance"):
        parts.append(json.dumps(appearance, sort_keys=True))
    if snap.entity_type.value == "ELLIPSE" and {"major_axis", "ratio"} <= snap.attributes.keys():
        parts.append(str(ellipse_fingerprint(snap.attributes)))
    if snap.entity_type.value in ("ARC", "CIRCLE"):
        attrs = snap.attributes
        normal = attrs.get("extrusion", (0, 0, 1))
        dimensions = [attrs.get("radius", 0.0), attrs.get("thickness", 0.0), *normal]
        if snap.entity_type.value == "ARC":
            start, end = attrs.get("start_angle", 0.0), attrs.get("end_angle", 360.0)
            dimensions.extend([round(start, 6) % 360, arc_angle_span_deg(start, end)])
        parts.append(str(tuple(round(float(v), 6) or 0.0 for v in dimensions)))
    if snap.entity_type.value == "LWPOLYLINE" or snap.attributes.get("classic_2d"):
        parts.extend(
            [
                str(snap.attributes.get("closed", False)),
                str(round(float(snap.attributes.get("const_width", 0.0)), 9)),
                str(tuple(round(v, 9) for v in snap.attributes.get("extrusion", (0.0, 0.0, 1.0)))),
                str(active_segments(snap.attributes)),
            ]
        )
    if snap.attributes.get("classic_2d"):
        parts.extend(
            str(round(float(snap.attributes[key]), 9))
            for key in ("default_start_width", "default_end_width")
        )
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode()).hexdigest()


def _scored_matching(
    master_snaps: list[GeometrySnapshot],
    revision_snaps: list[GeometrySnapshot],
    tolerance: float,
) -> tuple[
    list[ScoredMatch],
    list[GeometrySnapshot],
    list[GeometrySnapshot],
]:
    """Confidence-scored matching using per-type scoring functions.

    For each master entity:
    1. find_candidates filters revision pool by (type, layer) + tolerance
    2. score_match scores each candidate using type-specific logic
    3. Global greedy assignment picks highest-score pairs first
    4. Runner-up tracking flags ambiguous matches

    Returns:
        (pairs, remaining_master, remaining_revision)
    """
    # Build scored candidates across all master entities
    # Each entry: (score, master_idx, revision_idx, explanation)
    scored_candidates: list[tuple[float, int, int, MatchExplanation]] = []

    # Index revision snaps for lookup by object identity
    rev_index: dict[int, int] = {}
    for ri, r_snap in enumerate(revision_snaps):
        rev_index[id(r_snap)] = ri

    for mi, m_snap in enumerate(master_snaps):
        candidates = find_candidates(m_snap, revision_snaps, tolerance)
        for r_snap, _dist in candidates:
            ri = rev_index[id(r_snap)]
            s, explanation = score_match(m_snap, r_snap, tolerance)
            scored_candidates.append((s, mi, ri, explanation))

    # Sort descending by score (highest confidence first)
    scored_candidates.sort(key=lambda x: -x[0])

    # Track per-master scores for runner-up computation
    scores_by_master: dict[int, list[float]] = defaultdict(list)
    for s, mi, _ri, _expl in scored_candidates:
        scores_by_master[mi].append(s)

    # Greedy assignment: highest score first, skip already-matched
    matched_m: set[int] = set()
    matched_r: set[int] = set()
    pairs: list[ScoredMatch] = []

    for s, mi, ri, explanation in scored_candidates:
        if mi in matched_m or ri in matched_r:
            continue

        # Runner-up: second-best score for this master
        master_scores = scores_by_master[mi]
        runner_up_score: float | None = None
        if len(master_scores) > 1:
            # Scores are in insertion order; find the second-best
            sorted_scores = sorted(master_scores, reverse=True)
            runner_up_score = sorted_scores[1]

        ambiguous = runner_up_score is not None and (s - runner_up_score) < 0.1

        pairs.append(
            ScoredMatch(
                master=master_snaps[mi],
                revision=revision_snaps[ri],
                confidence=s,
                method=MatchMethod.spatial,
                runner_up_score=runner_up_score,
                ambiguous=ambiguous,
                explanation=explanation,
            )
        )
        matched_m.add(mi)
        matched_r.add(ri)

    remaining_master = [master_snaps[i] for i in range(len(master_snaps)) if i not in matched_m]
    remaining_revision = [
        revision_snaps[i] for i in range(len(revision_snaps)) if i not in matched_r
    ]

    return pairs, remaining_master, remaining_revision


def _centroid_distance(a: Point2D, b: Point2D) -> float:
    """Euclidean distance between two points."""
    return math.hypot(a.x - b.x, a.y - b.y)
