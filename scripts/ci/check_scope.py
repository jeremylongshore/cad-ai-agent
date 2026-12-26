"""Choose checks from the event's actual diff and validate their final results."""

import json
import os
import re
import subprocess
import sys

PACKAGED = {b"README.md", b"CHANGELOG.md"}
GUIDES = {b"AGENTS.md", b"CLAUDE.md", b"GEMINI.md"}


def scope(base: str) -> str:
    """Only ordinary edits to existing root documentation qualify."""
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        return "full"
    try:
        diff = subprocess.check_output(
            [
                "git",
                "diff",
                "--raw",
                "-z",
                "--no-renames",
                "--no-ext-diff",
                "--ignore-submodules=none",
                base,
                "HEAD",
                "--",
            ]
        )
    except subprocess.CalledProcessError:
        print("Base unavailable, running all checks", file=sys.stderr)
        return "full"
    # Without rename detection, a rename is a deletion plus an addition.
    fields = diff.split(b"\0")
    if fields.pop() or not fields or len(fields) % 2:
        return "full"
    selected = "guides"
    for header, path in zip(fields[::2], fields[1::2], strict=True):
        if not re.fullmatch(rb":100644 100644 [0-9a-f]+ [0-9a-f]+ M", header):
            return "full"
        if path in PACKAGED:
            selected = "package"
        elif path not in GUIDES:
            return "full"
    return selected


def validate(workflow: str, needs: dict, main_push: bool) -> None:
    """Accept skipped jobs only where the selector explicitly permits them."""
    selector = {"ci": "drift-check", "wheel": "scope"}[workflow]
    selected = needs[selector]["outputs"]["scope"]
    if selected not in {"full", "package", "guides"}:
        raise ValueError(f"Unexpected scope {selected!r}")
    required = {selector: True}
    if workflow == "ci":
        required["audit-harness"] = True
        for job in ("lint", "frontend-lint", "typecheck", "test"):
            required[job] = selected == "full"
        required["benchmark"] = main_push and selected == "full"
    else:
        required["installed-example"] = selected != "guides"

    for job, run in required.items():
        expected = "success" if run else "skipped"
        actual = needs.get(job, {}).get("result")
        print(f"{job}: expected {expected}, got {actual}", flush=True)
        if actual != expected:
            raise ValueError(f"Unexpected result for {job} under {selected}")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        print("scope=" + scope(os.environ.get("BASE_SHA", "")))
    else:
        validate(
            sys.argv[1],
            json.loads(os.environ["CHECKS"]),
            os.environ.get("GITHUB_EVENT_NAME") == "push",
        )
