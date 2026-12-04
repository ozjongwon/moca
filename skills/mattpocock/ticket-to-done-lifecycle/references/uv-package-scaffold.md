# uv package scaffold (case: moca T1, ozjongwon/moca #2, 2026-12-03)

Empty repo → runnable harness in one ticket. Sequence and decisions that worked.

## Sequence

1. pyproject.toml: setuptools backend, src layout (`[tool.setuptools.packages.find] where=["src"]`), `[project.scripts]` entry, `[dependency-groups] dev` with the exact pinned versions the sibling project uses (pytest/ruff/pyright/pre-commit).
2. Module packages as docstring-only `__init__.py` placeholders matching the architecture doc's layout, plus `__main__.py`.
3. typer CLI: single `@app.callback(invoke_without_command=True)` handling `--version`/`-V`; planned-but-unbuilt commands named in the `epilog`, NOT as fake subcommands.
4. Smoke tests at the two seams: CLI entry behavior (CliRunner: version output, --help exit 0) and importability of every module package (the list doubles as the acceptance check).
5. `.pre-commit-config.yaml` mirroring the sibling project's pins; pytest as a local `uv run pytest` hook.
6. Verify: `uv sync` (from scratch) → `uv run <pkg> --version` → `--help` → `pre-commit run --all-files` (git add first — untracked files make every hook report 'no files to check', a false pass; see references/ci-workflow-testing.md).

## Decisions worth repeating

- Single-source the version: `__version__ = importlib.metadata.version("moca")` in `__init__.py`; never restate the number outside pyproject.
- Before inventing CLI surface, read the product docs — UC docs may define flag-form entry points (`moca --resume`) rather than subcommands.
- Test names claim only what they exercise: a `python -m pkg` subprocess test is not a console-script test. Add a real `shutil.which("pkg")` test for the installed entry point.

## Review lens that paid off

Run the standards review against the repo's own docs, not just the ticket: the top finding was a `.gitignore` contradicting the architecture doc's directory layout (ignored all of `.moca/` where the doc keeps config/skills committable, sessions ignored). Second findings: duplicated version string, and a test name overclaiming its coverage.
