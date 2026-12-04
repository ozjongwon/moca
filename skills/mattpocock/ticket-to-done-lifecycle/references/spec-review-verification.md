# Spec-review verification techniques

How to verify an implementation against its spec when reviewing (the Spec axis of `code-review`, or step 4 "Review" of this lifecycle). Three techniques: recover the real spec, walk each verb to its mechanism, verify against the world — not the diff.

## 1. Recover the real spec from stub issue bodies

Auto-imported GitHub issues often carry only a summary: priority, dependencies, and a pointer like `**Original Ticket:** .scratch/.../NN-name.md`. The actionable checklist lives in the pointed-to file, which a later cleanup commit may have deleted from the working tree.

```bash
git log --all --oneline -- <ticket-path>   # find the commit that added it
git show <commit>:<path>                    # recover the full checklist
```

Also: `gh issue view` can fail on a GraphQL deprecation error (Projects classic sunset — `GraphQL: Projects (classic) is being deprecated...`). Fall back to `gh api repos/<owner>/<repo>/issues/<n> --jq '{title, state, body}'` and fetch comments with `gh api repos/<owner>/<repo>/issues/<n>/comments --jq '.[].body'`.

Reviewing against the stub alone produces false "missing requirement" findings — or misses the real checklist entirely.

## 2. Walk each spec verb to its mechanism

For each requirement, find the concrete config that delivers it. Absence of a mechanism is a review finding even when everything "runs fine" — silent platform defaults mask the gap:

- "test suite with appropriate **timeouts**" → job/step needs `timeout-minutes:` (GitHub's default is 360 min when the key is absent)
- "status **badges** in README" → grep for `img.shields.io` / `actions/workflows/`; a prose CI paragraph is not a badge
- "document setup **and maintenance**" → setup alone (triggers, steps, runner) is half; maintenance = how to bump pinned versions/actions
- "**if needed**" escape hatches ("matrix builds") are legitimately satisfied by documenting why not

## 3. Verify action pins against the registry, not the format

Structural workflow tests validate shape, not resolvability. A test asserting every `uses:` ref matches `^v[0-9]+$` passes locally while the first real CI run fails on an unresolvable ref.

```bash
gh api 'repos/<owner>/<action>/git/matching-refs/tags/v' --jq '.[].ref' | sort -V | tail -5
gh api repos/<owner>/<action>/branches --jq '.[].name' | grep -x '<major>' || echo "NO <major> branch"
```

- Some action repos **stop publishing floating major tags** after a version. Real case: `astral-sh/setup-uv` floating majors stop at `v7` — `@v10` exists only as full tags (`v10.0.0`…`v10.4.0`). `actions/checkout` publishes continuous floating majors. The same-looking pin can be valid on one action and broken on another.
- `gh api repos/o/r/git/refs/tags/v10` exits 1 with "expected an object but got: array" when the ref is missing — treat that error as a missing-ref signal, then confirm with `matching-refs`.
- Fix: pin to a published floating major (`@v7`), a full tag (`@v10.4.0`), or a commit SHA.

## Also: run the tests, don't trust them

Execute the added/changed test files locally (`.venv/bin/python -m pytest tests/<file> -q`) and grep what the invoked gates expand to (read the Makefile targets `make lint`/`typecheck`/`test` run) so findings state what actually executes. Sanity-check gate commands are CI-safe — no live-LLM or network dependency (in zabm, `zabm health` is an offline version + pinned-dependency check in `src/zabm/cli.py`, which is why the first gate was safe).

## Report shape that landed well

Three sections (missing/partial · scope creep · looks wrong), each finding quoting the spec line, ≤400 words, ending with a prioritized "top fix" line. Scope-creep items that are benign hardening get reported as "reasonable, but not in the ticket" — not silently blessed, not demanded removed.
