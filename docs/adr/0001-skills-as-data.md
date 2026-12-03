# ADR-0001: Skills are data, not code

- Status: accepted
- Date: 2026-12-03
- Deciders: jc + design session (grilling round 1, Q2)

## Context

moca's workflow layer is Matt Pocock's engineering skills (to-spec, to-tickets, implement, triage, code-review, grilling, …). There are two ways to host them:

1. **Skills as code** — reimplement each workflow natively in the harness (a `Triagemanager`, a `SpecPublisher` class, …). Type-safe, IDE-friendly, but every upstream skill change becomes a code change, and the 40-skill tree is a large surface to mirror.
2. **Skills as data** — treat each SKILL.md as plain markdown with frontmatter; the harness parses the frontmatter, injects the body into context on invocation, and supplies the generic tool loop the instructions assume.

The skills' own instructions already assume a generic agent environment: they speak of tools (read, edit, exec, gh), of a tracker configured in `docs/agents/*.md`, and of interview rounds conducted through user interaction. None of them require compiled support in the harness.

## Decision

Skills are data. The harness contains zero skill-specific logic: no skill name appears in harness code. One generic runtime handles discovery (scan skill dirs for `*/SKILL.md`, parse frontmatter), description (names+descriptions into the system prompt — Progressive Disclosure), load (inject body on demand via the `skill` tool or `/slash` invocation), and invoke (carry args as text).

All 40 upstream skills are vendored unmodified, plus a VENDORED-NOTICE.md naming the upstream source. Skills directories are configurable; the vendored tree is the default last entry.

## Consequences

- Upstream skill updates are file copies, not merges of reimplemented logic.
- The harness stays small (~3k-line target) because 40 workflows share one runtime.
- Skill quality is bounded by the model's ability to follow markdown instructions; errors that a compiled workflow would prevent must be caught by guardrails (step cap, failure-loop stop) instead.
- Testing treats skill bodies as data: the FakeProvider seam scripts how a model responds *to* a skill, never what the harness "does" for a skill.
- If a future skill genuinely cannot be expressed as data + tools, that is a signal to extend the tool loop generically — not to special-case the skill.
