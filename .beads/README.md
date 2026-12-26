# Working with Beads in this repository

Record the implementation plan, dependencies and acceptance checks in Beads before changing a module. Follow the feature-branch, sweep and review workflow in the [project agent instructions](../AGENTS.md#working-on-a-module).

The project tracker stores issues in Dolt. The file `.beads/issues.jsonl` is a passive export. Git publishes source changes and `bd dolt push` publishes issue commits to the configured Dolt remote.

From the checkout with the configured tracker, run:

```bash
bd prime
bd dolt remote list
bd dolt pull
bd ready --json
```

For a linked worktree, run issue commands from that configured checkout or use `bd -C /path/to/primary-checkout ready --json`. Check the remote with `bd dolt remote list` before publishing.

```bash
bd show <issue-id>
bd update <issue-id> --claim
bd close <issue-id> --reason "Describe the change and verification"
bd dolt commit -m "Describe the issue updates"
bd dolt pull
bd dolt push
```

Use `bd create --help` for issue types, priorities and dependencies. The root guide covers the [session handoff](../AGENTS.md#session-handoff).
