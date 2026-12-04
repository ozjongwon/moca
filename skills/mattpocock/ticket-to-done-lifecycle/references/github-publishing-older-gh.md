# Publishing tickets to GitHub with gh < 2.94

Verified on gh 2.46.0 (Debian 13). The `--add-sub-issue` and `--blocked-by` CLI flags quoted in docs/agents/issue-tracker.md don't exist there; the REST API does everything.

## Sequence

1. Create issues in dependency order (blockers first) so edges reference real numbers. One issue per ticket, `--label ready-for-agent`, `--body-file` for multi-line bodies. Keep a map: ticket -> issue number.
2. Batch-fetch database ids — both APIs take the db id, not the `#number` or node_id:

       gh api repos/OWNER/REPO/issues/N --jq .id

3. Attach each ticket as a sub-issue of the parent/spec issue:

       gh api --method POST repos/OWNER/REPO/issues/PARENT/sub_issues -F sub_issue_id=<child-db-id>

4. Add native blocking edges (CHILD is blocked by each blocker):

       gh api --method POST repos/OWNER/REPO/issues/CHILD/dependencies/blocked_by -F issue_id=<blocker-db-id>

5. Verify by reading back — never report the board wired from your own notes:

       gh api repos/OWNER/REPO/issues/N/dependencies/blocked_by   # JSON array with .number / .state

## Gotchas

- `gh label create` errors on duplicates; GitHub defaults (e.g. `wontfix`) may pre-exist with the same meaning. `gh label list` first, create only the missing.
- One tool call per issue/label/edge. Shell loops batching several write commands trip approval guardrails and hide which item failed.
- Publish in dependency order: an edge pointing at a not-yet-created issue cannot be set.
- The POSTs return the created link object — exit code is the signal; the verification GET is the proof.
