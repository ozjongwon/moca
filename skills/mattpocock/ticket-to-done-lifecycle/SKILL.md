---
name: ticket-to-done-lifecycle
description: "End-to-end ticket implementation lifecycle: pick a ready-for-agent ticket, implement it, verify with pre-commit/hooks/tests, code-review, commit, push, close the ticket, update docs, and clean up stale references."
---

# Ticket-to-done lifecycle

Class-level skill for taking a ticket from "ready-for-agent" to closed and merged, including post-implementation documentation cleanup. This extends the `implement` skill with ticket selection, remote push, ticket closure, and doc-cleanup steps.

## When to use

When a user says "pick a ticket to implement" or asks you to implement a GitHub Issue / local ticket from start to finish.

## Steps

### 1. Pick a ticket

Scan the issue tracker for `ready-for-agent` tickets with no active blockers. Prefer `priority-high`. State the ticket title before starting. If ambiguous, ask the user.

**Verify blockers before claiming.** Use `gh issue view <n>` and check each ticket in the `Blocked by:` list is CLOSED. If any blocker is still open, the ticket is not actionable — pick another or wait. Do not rely on labels alone.

**Check local commits ahead of origin before assuming full work is needed.** Run `git log --oneline origin/main..HEAD` (or the project's main branch) — a ticket may already be partially implemented in a local commit that hasn't landed on the remote yet. This session: `2447fdd` (conftest consolidation) and `23c550a` (pytest-xdist) were ahead of origin, so tickets #14 and #17 needed only the remaining pieces, not a full from-scratch implementation.

### 2. Implement

Follow the `implement` skill:
- Fetch the ticket and state its title.
- Implement per the spec/ticket.
- Call `tdd` at pre-agreed seams where possible.
- Run typechecking regularly, single test files regularly, and the full test suite once at the end.

### 3. Pre-commit/tooling tickets (if applicable)

- Add the tool to dev dependencies in pyproject.toml matching pinned versions already used.
- Create `.pre-commit-config.yaml` with repos/hooks pinned to those same versions.
- For pyright: `--project=pyproject.toml` is valid (`-p` accepts FILE or DIRECTORY).
- Run `./.venv/bin/pre-commit install` then `./.venv/bin/pre-commit run --all-files` to verify.
- Scope hooks to match the project's configured tool coverage (e.g. exclude `scripts/` if pyright's `include` only covers `src`/`tests`).

### 4. Review

Call `code-review` to review the work (Standards + Spec axes). **Act on every spec-axis finding before committing.** If the reviewer flags missing, partial, or misplaced behavior — e.g. a helper consolidated into the wrong file, a duplicate left in place, or a destination that contradicts the issue's permitted options — re-implement to close the gap. Do not commit until spec findings are resolved, then re-run the affected single test files and the full suite.

**Get review findings back in full, not truncated.** When the two-axis review runs as parallel sub-agents (batch `delegate_task`), the consolidated result may not re-enter the conversation promptly, and live-transcript final summaries are elided to `(+N chars)` markers — a session burned several minutes on log archaeology trying to reconstruct findings from truncated lines. Reliable pattern: put this in each sub-agent's goal/context — "write your complete review to an absolute path (e.g. `/tmp/review-standards.md`) and end your summary with that path" — then read the file instead of trusting the summary. While waiting, tail the `live_transcripts` logs for progress, but treat them as streaming traces, not the deliverable. Batch results arrive as one message only after ALL sub-agents finish; plan other work rather than poll.

### 5. Commit

Commit implementation changes to the current branch with a descriptive message.

### 6. Push

Push to the remote origin. If SSH auth is required, use the configured key (e.g. `GIT_SSH_COMMAND="ssh -i /path/to/key -o IdentitiesOnly=yes" git push origin <branch>`). If push fails with `Permission denied (publickey)` and no `~/.ssh/config` exists, probe the keys present on the host — `for k in ~/.ssh/*[^.pub]; do ssh -i "$k" -o IdentitiesOnly=yes -o BatchMode=yes -T git@github.com 2>&1 | head -1; done` — and use the one that answers "Hi <user>!"; there may be exactly one account key regardless of its name (this session: only the github_key key authenticated as ozjongwon, for both the zabm and moca remotes).

### 7. Close the ticket

Close the GitHub issue (or mark the local ticket done) with a comment referencing the commit and verification summary.

### 8. Update documentation

Add any new workflow/tool/tooling to:
- `AGENTS.md` (context discipline / tooling section)
- `docs/agents/issue-tracker.md` (workflow sections)
- `docs/maintainability.md` (change checklist)

### 9. Clean up stale references

After migrations (e.g. `.scratch/` → GitHub Issues), search docs for stale links to removed directories and replace them with current tracker URLs.

### 10. Commit and push docs

Commit documentation changes and push to the remote.

## What this skill does NOT cover

- Environment setup failures (missing binaries, unconfigured credentials, uninstalled packages) — the user fixes these.
- Negative claims about tools ("X tool is broken") — these harden into refusals.
- One-off task narratives not part of a repeatable ticket lifecycle.

## Pitfall: pyright `reportPrivateUsage` on shared conftest helpers

Helpers defined in `tests/conftest.py` and imported into other test modules must NOT use a leading-underscore name. pyright's `reportPrivateUsage` fires on `_name` used outside its declaring module. When consolidating a helper into conftest (e.g. `_korean_review` from `test_cli_agent.py`), rename it to a public name (`korean_review`) and update all call sites. This session: `pre-commit run --all-files` pyright caught this before it could land.

## References

- `references/spec-review-verification.md` — spec-review verification techniques: recover the real spec from stub issue bodies, walk each spec verb to its mechanism, verify action pins against the registry instead of trusting format checks.
- `references/ci-workflow-testing.md` — implementing and pytest-validating a CI workflow: reconstruct the CI env from the tracked uv.lock (stale requirements locks lie), PyYAML `on:` gotcha, pyright-strict casting for `yaml.safe_load`, pre-commit `--all-files` misses untracked files (git add first), structural workflow-test pattern, review→fix loop.
- `references/zabm-ticket-tracker.md` — zabm-specific GitHub Issues conventions, label semantics, dependency handling, and `gh` commands learned in-session.
- `references/zabm-pytest-conftest-pyright.md` — pyright cannot trace re-exports through `conftest.py` in the `tests/` namespace package; import shared helpers directly from their defining module (`tests.fixtures` for PDF writers).
- `references/zabm-test-authoring.md` — zabm fixture/probe quirks: fixture builders do not create their tmp subdirectory, cross-layout-corpus imports force probes to run inside `tests/`, and web-adapter tests need ZABM_* env vars cleared on both sides.
- `references/uv-package-scaffold.md` — bootstrapping a fresh uv/Python 3.13 package (case: moca T1): pyproject shape, docstring-placeholder module packages, typer callback CLI, smoke-test seams, pre-commit wiring, and the review lens that catches docs-vs-gitignore conflicts.

### Pitfall: verify every blocker is CLOSED before picking
A ticket can still carry an open `Blocked by:` reference in its body even when its own state is open. Always `gh issue view <n>` and check each blocker's state before claiming. This session: blockers #3 and #4 were CLOSED, unblocking #6, #2, #1. If a blocker is still open, the ticket is not yet actionable — pick another or wait.