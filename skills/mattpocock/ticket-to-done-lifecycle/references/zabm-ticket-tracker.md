# zabm ticket tracker conventions (session-specific)

Source of truth: GitHub Issues at https://github.com/ozjongwon/zabm/issues
Repo context: /home/jc/Projects/zabm, active branch main → origin/main

## Label semantics (docs/agents/triage-labels.md)
- `ready-for-agent` — fully specified, ready for an AFK agent to pick up
- `needs-triage` — maintainer needs to evaluate first
- `priority-high` / `priority-medium` / `priority-low` — priority tier
- User preference (this session): all language-extension tickets #8–#13 deprioritized to `priority-low`

## Dependency handling (AGENTS.md issue-tracker + domain.md)
- Use GitHub's "Blocked by" feature for dependencies
- A ticket's `Blocked by:` list appears in its body (auto-imported from .scratch/)
- Before picking: `gh issue view <n>` and check the blockers. If every blocker is CLOSED, the ticket is actionable even though it isn't closed itself.
- Closed tickets #3 (Test infrastructure investigation) and #4 (Pre-commit hooks setup) unblocked #6, #2, #1 this session.

## Picking order (AGENTS.md)
- Scan `ready-for-agent` with no active blocker, high priority first
- State the ticket title before starting work
- Assign yourself (`gh issue edit <n> --add-assignee ozjongwon`) when claiming

## Closing (AGENTS.md)
- Close the issue with a comment linking the commit and the verification run
- If you update docs after migration (.scratch/ → GitHub Issues), commit and push doc changes too

## Useful gh commands
- `gh issue list --repo ozjongwon/zabm --label ready-for-agent --state open --limit 20 --json number,title,labels --jq '.[] | "\(.number)\t\(.title)\t\(.labels | map(.name) | join(","))"'`
- `gh issue view --repo ozjongwon/zabm <n> --json number,title,body,labels,state --jq '.'`
- `gh issue edit --repo ozjongwon/zabm <n> --add-label priority-low`
- `gh issue edit --repo ozjongwon/zabm <n> --add-assignee ozjongwon`
