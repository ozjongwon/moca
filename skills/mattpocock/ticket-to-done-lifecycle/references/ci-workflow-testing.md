# Implementing and pytest-validating a CI workflow

From implementing zabm #6 (GitHub Actions verify pipeline, TDD'd in `tests/test_ci_workflow.py`). Class-level: any repo getting its first CI workflow or extending one.

## Environment reconstruction: trust the tracked uv.lock over stale requirements locks

- pyproject `dependency-groups` (dev/test/eval) land in `uv.lock`; hand-maintained `requirements/*.lock` files can be stale bootstrap artifacts missing them (zabm: `pytest-xdist` — required by `addopts = "-n auto"` — `pre-commit`, and `pyyaml` were in `uv.lock` only). The CI env is `uv sync --locked --all-groups` from the tracked `uv.lock`, which reproduces the working venv exactly.
- To cross-check what a venv really contains, inspect `.venv/lib/python3.X/site-packages/*.dist-info` directories. uv-managed venvs have no `pip` module (`python -m pip` fails), so `pip list` is unavailable.
- Slow-test policy: measure full-suite runtime before deciding (zabm full suite: ~2:49 including slow tests). Slow-marked tests that use `file://` PDF fixtures and 127.0.0.1 stub servers are network-isolated and CI-safe — run everything rather than deselecting `-m "not slow"`.
- Do not build scratch venvs outside the repo to probe lock behavior; derive answers from the tracked lock plus dist-info metadata in the existing venv.

## GitHub Actions YAML gotchas

- PyYAML (YAML 1.1) parses a bare `on:` key as boolean `True`. Quote it in the workflow (`"on":`) and have validation tests read it via `.get("on")` + `isinstance(..., dict)` so either spelling surfaces as a mapping failure rather than a silent pass.
- Validate only current, verifiable action versions: fetch from the registry (`gh api repos/<owner>/<repo>/releases/latest --jq .tag_name` or the action's own `action.yml` inputs) instead of assuming input names or versions. See `references/spec-review-verification.md` for the floating-major-tag caveat (`astral-sh/setup-uv` floating majors stop at v7).

## pyright strict over yaml.safe_load

`yaml.safe_load` returns `Any`; strict mode then rejects `dict[Unknown, Unknown]` and Unknown leaking from `or {}`, `.values()`, and list iteration. Cast at every narrowing point:

- `cast(dict[str, Any], loaded)` after the isinstance check.
- Iterate steps as `cast("list[Any]", steps)`, and cast each step dict inside the loop.
- Wrap unions: `cast(dict[str, Any], step.get("with") or {})`.

Centralize the casting in helpers (`steps_of`, `job_steps`) so the test bodies stay readable. Expect 2–3 pyright iterations on the first run of such a file.

## pre-commit --all-files misses untracked files

`pre-commit run --all-files` scans only git-tracked paths. A brand-new test file passes `--all-files`, then the commit-time hook run fails on that same file. This session: untracked `tests/test_ci_workflow.py` passed, then `git commit` failed on ruff SIM300 (Yoda condition) plus 19 pyright strict Unknown errors. Sequence that works: `git add` new files FIRST, then run `--all-files`, then commit. Also: ruff flags `EXPECTED <= set(x)` as SIM300 — write `set(x) >= EXPECTED`.

## Structural validation test pattern

Test the workflow's observable decisions, not full fidelity:

- triggers (`on` includes push + pull_request), runner image, `permissions: contents: read`;
- every `uses:` pinned to a major version;
- pin agreement with the bootstrap installer — parse `readonly UV_VERSION="..."` from `scripts/install-dev.sh` and `.python-version` as independent sources of truth (cross-file, not tautological);
- dependencies installed with `uv sync --locked`;
- exact gate sequence: last N step names == the make targets (`health`, `lint`, `typecheck`, `test`);
- explicit `timeout-minutes` bound (GitHub defaults to 360 minutes when absent);
- README badge regex (image + link target, single line);
- the test gate invokes the gate command (`make test`), not an implementation string (`pytest`), when gates route through a Makefile — and does not exclude the slow marker.

## Review → fix loop

Run `code-review` after the first commit; act on spec-axis findings with the same red-green loop (failing test, then `timeout-minutes:` / badge / doc line), re-run hooks and the full suite, then commit the fixups separately with the review findings in the message.
