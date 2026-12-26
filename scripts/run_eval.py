#!/usr/bin/env python3
"""Capability scorecard evaluation runner.

Usage:
    python scripts/run_eval.py                    # Run all scorecard entries (mock)
    python scripts/run_eval.py --family qna       # Run only qna entries
    python scripts/run_eval.py --output results/  # Save JSON results

Accepts the scorecard or tests/fixtures/realworld_prompts.json. Evaluates
routing and terminal responses only. Never invokes a planner or writes a drawing.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))


from cad_dxf_agent.llm.intent_router import IntentRouter  # noqa: E402
from cad_dxf_agent.llm.router_evaluation import evaluate_route  # noqa: E402
from cad_dxf_agent.models.scorecard_schema import (  # noqa: E402
    ScorecardEntry,
    ScorecardResult,
    ScorecardSummary,
    ScoreVerdict,
)


def load_entries(path: Path, family: str | None = None) -> list[ScorecardEntry]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else data.get("entries", data.get("prompts", []))
    entries = []
    for row in rows:
        if "expected_family" in row:
            row = {**row, "entry_id": row["id"], "task_family": row["expected_family"]}
        entry = ScorecardEntry.model_validate(row)
        if not family or entry.task_family == family:
            entries.append(entry)
    return entries


def main():
    parser = argparse.ArgumentParser(description="Run capability scorecard")
    parser.add_argument(
        "--entries",
        default=str(PROJECT_ROOT / "tests" / "eval" / "scorecard_entries.json"),
        help="Path to scorecard entries JSON",
    )
    parser.add_argument("--family", help="Filter to one task family")
    parser.add_argument("--output", help="Directory to save results JSON")
    args = parser.parse_args()

    entries_path = Path(args.entries)
    if not entries_path.exists():
        print(f"ERROR: {entries_path} not found", file=sys.stderr)
        sys.exit(1)

    entries = load_entries(entries_path, args.family)
    if not entries:
        parser.error("No entries selected")
    print(f"Running {len(entries)} routing cases...")
    router = IntentRouter()
    summary = ScorecardSummary()
    for entry in entries:
        try:
            result = evaluate_route(entry, router)
        except Exception as exc:
            result = ScorecardResult(
                entry_id=entry.entry_id, verdict=ScoreVerdict.ERROR, failure_reason=str(exc)
            )
        summary.results.append(result)
        print(f"  {result.verdict.upper():5s}  {result.entry_id} {result.failure_reason or ''}")

    summary.compute()

    print(f"\n{'=' * 50}")
    print(f"Total: {summary.total_entries}")
    print(f"Passed: {summary.passed}")
    print(f"Failed: {summary.failed}")
    print(f"Errors: {summary.errors}")
    print(f"Pass rate: {summary.pass_rate:.1%}")
    print(f"Exact family: {summary.exact_matches}/{summary.total_entries}")
    print(f"Terminal behavior: {summary.refusals_passed}/{summary.refusals_checked} checked")
    print("End-to-end safety, quality and composite: unmeasured")
    for family, cases in sorted(summary.ideal_gaps.items()):
        print(f"Ideal gap {family}: {len(cases)}")

    if args.output:
        out_dir = Path(args.output)
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        out_path = out_dir / f"scorecard-{ts}.json"
        out_path.write_text(json.dumps(summary.model_dump(), indent=2, default=str))
        print(f"Results saved to {out_path}")

    sys.exit(0 if summary.failed == 0 and summary.errors == 0 else 1)


if __name__ == "__main__":
    main()
