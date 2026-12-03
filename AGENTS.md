# moca

Lightweight, Skills-first coding agent for Debian Linux. Python 3.13 + uv. See `CONTEXT.md` for shared language, `BRIEF.md` for goals/use cases, `ARCHITECTURE.md` for modules and slices.

## Project docs

- `CONTEXT.md` — shared language: the terms every spec, ticket and comment uses
- `BRIEF.md` — product brief: goals, non-goals, use cases UC1–UC10, constraints
- `ARCHITECTURE.md` — modules, public interfaces, config shape, suggested slices

## Agent skills

### Issue tracker

Issues live in GitHub Issues on `ozjongwon/moca`, managed with the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles use their default label strings (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `CONTEXT.md` (this repo's glossary) and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
