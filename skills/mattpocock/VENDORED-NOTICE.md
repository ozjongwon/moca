# Vendored Skills

This directory (`skills/mattpocock/`) contains a verbatim copy of the 40
upstream Matt Pocock engineering skills, used by moca under ADR-0001
("Skills are data, not code").

**Source:** `mattpocock/skills` — the engineering Skills that drive Matt
Pocock's software-factory workflow (to-spec, to-tickets, implement, tdd,
code-review, triage, grilling, wayfinder, …).

**How they're used:** moca's `skills` module discovers `*/SKILL.md` under the
configured skill directories (user `~/.moca/skills`, project `.moca/skills`,
then this vendored tree last), parses the frontmatter, and injects each skill's
body into context on invocation (`/name args` or the `skill` Tool). No skill
name is hard-coded in the harness; skill bodies are data, not code.

**Not modified:** the vendored skill folders are copied unmodified from
upstream. If you want project-local or user-level skills, add them under
`.moca/skills/` or `~/.moca/skills/` — those take precedence over the vendored
tree on name clash.

**Upstream skill list (40):**

ask-matt, codebase-design, code-review, diagnosing-bugs, domain-modeling,
grill-with-docs, implement, implement-spec, improve-codebase-architecture, pr,
prototype, research, retro, setup-matt-pocock-skills, tdd, to-spec, to-tickets,
triage, wayfinder, wizard, chief-of-staff, claude-handoff, loop-me,
setup-ts-deep-modules, software-factory, writing-beats, writing-fragments,
writing-shape, git-guardrails-claude-code, migrate-to-shoehorn,
scaffold-exercises, setup-pre-commit, grilling, grill-me, handoff, teach,
to-questionnaire, wait-what, writing-for-agents, ticket-to-done-lifecycle.
