# moca: Product Brief

Terms are defined in `CONTEXT.md`. This brief supersedes the spec in issue #1 where the two differ; issue #1 will be updated to match. Input for the PRD skill.

## Problem

I want a coding agent I fully understand and control. Existing agents are large, tied to specific model vendors, or hard to adapt to a Skills-first workflow. I want a small harness where (1) the underlying model is a config choice, and (2) Skills are the primary way work gets structured: spec, tickets, TDD, diagnosis, architecture review.

## Goals

1. **Skills-first.** The harness's main job is to host Skills well: discover, describe, load, and invoke them. Engineering workflow lives in Skills, not in harness code.
2. **Switchable models.** Changing the Active Profile is one command and works mid-Session with no loss of Transcript. A Fallback Chain keeps a Session alive when a Provider fails.
3. **Light-weight.** Small codebase a single person can read in an afternoon. Target: under ~3,000 lines, few dependencies.
4. **Safe by default on Debian.** Commands run in a Sandbox; destructive actions need Approval.
5. **Dogfoodable.** Once basic Skill support exists, moca is used to build the rest of moca.

## Non-goals (v1)

- No native Anthropic (or other non-OpenAI-compatible) adapter; OpenAI-compatible endpoints only.
- No GUI or web UI; terminal only.
- No messaging gateways (Slack, Telegram, etc.).
- No subagents or parallel agents.
- No autonomous long-running or scheduled runs.
- No built-in memory beyond Transcript resume and Context Files.
- No Windows or macOS support; Debian Linux only.
- No Skill authoring features; Skills are plain files edited by hand.

## Users

Primary: me, a developer working in a git repo on Debian, using a terminal.

## Use cases

Each has acceptance criteria that the PRD and tickets should preserve.

### UC1. Start a Session in a project
Run `moca` in a directory. The agent loads Context Files, builds the Skill Registry and shows the Active Profile.
- Missing Context Files are not an error.
- Startup prints the number of Skills discovered and the Active Profile name.

### UC2. Ask a question about the code
User asks something; the agent reads files with `read`, `glob`, `grep` and answers.
- Read-only Tool Calls need no Approval.
- The agent stops after a configurable Step cap and says so.

### UC3. Edit code with approval
The agent proposes an `edit` or `write`; the user sees a diff and approves or rejects.
- Rejection is reported back to the model as a result so it can adapt.
- Nothing is written before Approval unless the Safety Policy says allow.

### UC4. Run commands safely
The agent runs shell commands (tests, builds) through `bash` in the Sandbox.
- Commands time out after a configurable limit.
- Output returned to the model is truncated with a clear marker.
- Commands outside the project directory are denied by default.
- Destructive commands (force-push, `reset --hard`, `rm -rf`, repo-scoped `gh` writes, system-path chmod/chown) hit the denylist and need Approval or are denied; the list is extendable in config.

### UC5. Invoke a User-invoked Skill
User types `/tdd` (or any Skill name). The harness performs a Skill Load and runs the Turn with the Skill's instructions.
- Unknown Skill names produce a helpful error listing close matches.
- Arguments after the name are passed to the Skill as text.

### UC6. Model-invoked Skill selection
During a Turn the model decides a Skill fits and loads it via a `skill` Tool.
- The model sees only names and descriptions until it loads one.
- Loaded Skills are noted in the Transcript.

### UC7. Switch model mid-Session
User runs `/model <profile>`. The next Step uses the new Active Profile.
- Transcript and loaded Skills are preserved.
- Unknown profile names list available ones.
- If the new model has a smaller context window, the harness warns before the next Step.

### UC8. Resume a Session
`moca --resume` reopens the latest Session for this directory from its Transcript (Transcripts live under `~/.moca/sessions/`, keyed by project directory).
- Active Profile at the end of the old Session is restored unless overridden.

### UC9. Run the engineering workflow end to end
Using Matt Pocock's Skills: configure repo with `/setup-matt-pocock-skills`, align on a plan, produce a PRD, break it into issues, then implement a Slice with `/tdd`.
- Works with the issue tracker set to local files, with no network dependency beyond the model Provider.
- This use case is the main integration test for the harness.

### UC10. Inspect what happened
User can print the Transcript of the current Session in readable form, including Tool Calls, results, Skill Loads and model switches.

## Constraints

- OS: Debian Linux. Standard tools (git, bash, ripgrep, bubblewrap) are assumed present.
- Providers: OpenAI-compatible endpoints only in v1 (no native Anthropic adapter); at least two Provider configurations reachable for /model switching and the Fallback Chain.
- Skills: SKILL.md files with name and description frontmatter. Skill folders can contain reference files.
- Config: a single human-editable `config.yaml`; all persistent state (config, .env, user skills, session Transcripts) lives under `~/.moca/`. API keys come from environment variables, never stored in config.
- Language: **Python 3.13 on uv** (decided; supersedes the earlier TypeScript default).

## Success criteria

- I can complete UC9 on a small real project using only moca.
- Switching between at least two Providers requires no code changes.
- The harness's own tests run in the Sandbox and pass.

## Open questions

1. How should a Skill that expects another agent's features (for example calling another Skill) degrade gracefully?
2. Should Skills be loaded from user-level and project-level directories, and which wins on name clash?
3. ~~Should the `skill` Tool exist at all, or should the model just `read` SKILL.md files by path?~~ **Decided: yes, a dedicated `skill` Tool** — it performs the Skill Load, records `skill_load` in the Transcript, and enforces Progressive Disclosure; plain `read` of skill files stays possible but unofficial.
4. What is the minimum context-window size we support?
