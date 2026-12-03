# moca: Shared Language

moca is a light-weight coding agent that runs on Debian Linux, switches between LLM providers, and uses Skills as its main workflow.

This document defines the terms used in every spec, ticket and code comment in this repo. If a term here conflicts with everyday usage, this document wins. Use the **bold** term; avoid the listed aliases.

## Core

**Agent**
The whole running system a user talks to: harness + model + skills. Not just the model.
_Avoid:_ bot, assistant.

**Harness**
The code in this repo: the loop, tools, skill runtime, provider layer and safety. Everything except the model itself and the skills' content.
_Avoid:_ framework, runtime (when meaning the whole thing).

**Moca Home**
The user-level directory `~/.moca/` holding all persistent state: config.yaml, .env (API keys), user-level Skills, and every Session's Transcript.
_Avoid:_ config dir, dotfolder.

**Session**
One continuous working conversation in one project directory, with its own Transcript. Can be resumed.
_Avoid:_ chat, thread.

**Turn**
One user message and everything the agent does until it hands control back to the user.

**Step**
One model call plus the Tool Calls it requested and their results. A Turn contains one or more Steps.

**Transcript**
The append-only JSONL record of a Session: messages, Tool Calls, results, model switches. Stored under `~/.moca/sessions/` for every project. The source of truth for resuming.

**Guardrail**
A harness rule that corrects or stops a runaway Session: the Step cap, the failure-loop warn/hard-stop, and the context-budget warning. Configured under `limits`.
_Avoid:_ limit (ambiguous), circuit breaker.

## Models

**Provider**
A backend that serves models through an API (for example an OpenAI-compatible endpoint, Anthropic, a local Ollama server). The harness talks to Providers only through the Provider interface.
_Avoid:_ vendor, backend, LLM (when meaning the service).

**Model Profile**
A named entry in config: Provider + model id + parameters (temperature, max tokens, context window). Users switch Model Profiles, not raw model strings.
_Avoid:_ preset, model config.

**Active Profile**
The Model Profile used for the next Step. Can change mid-Session.

**Fallback Chain**
An ordered list of Model Profiles tried, in order, when the Active Profile's Provider fails with an auth error, rate limit or server error. The next Step uses the first reachable profile.
_Avoid:_ retry loop, failover list.

## Tools

**Tool**
A function the model can call: `read`, `write`, `edit`, `glob`, `grep`, `bash`, `ask_user`, and `skill`. Has a name, a JSON-schema input and a text result.
_Avoid:_ function, action, plugin.

**Tool Call**
One request by the model to run a Tool with specific arguments.

**Approval**
The user's explicit yes/no on a Tool Call that the Safety Policy marked as needing one.

**Safety Policy**
The rules deciding for each Tool Call: allow, ask or deny. Lives in config.

**Sandbox**
The restricted environment `bash` runs in (container or bubblewrap), limited to the project directory by default.

## Skills

**Skill**
A folder containing a `SKILL.md` (frontmatter + instructions) and optional reference files. A Skill is data, not code: the harness never hard-codes a specific Skill's behaviour.
_Avoid:_ plugin, prompt, command, workflow (when meaning one Skill).

**Skill Registry**
The in-memory index of all discovered Skills (name + description + path), built at Session start from the configured skill directories.

**User-invoked Skill**
A Skill the user triggers explicitly, typically as `/skill-name`. May invoke Model-invoked Skills, but never another User-invoked Skill.

**Model-invoked Skill**
A Skill the model may load on its own when the task fits its description.

**Skill Load**
The act of reading a Skill's full `SKILL.md` body into context. Happens on demand, never at startup (see Progressive Disclosure).

**Progressive Disclosure**
Only each Skill's name and description are always in context. The body is loaded on Skill Load. Reference files inside the Skill folder are read only when the body points to them.

**Repo Config**
The per-project settings the engineering Skills expect: issue tracker, triage labels, where docs live. Created by running `/setup-matt-pocock-skills` once per repo.

## Project context

**Context File**
A markdown file loaded into every Session for the project: `AGENTS.md`, `CONTEXT.md`, and the repo's `docs/agents/*.md`. This file is one.

**Slice**
A vertical, independently shippable piece of work that cuts through all layers and can be tested end to end. Tickets are Slices, not layers.
_Avoid:_ task (too vague), component.

## Relationships

- A Session has one Transcript and one Active Profile at a time.
- A Turn has one or more Steps; a Step has zero or more Tool Calls.
- A Tool Call passes through the Safety Policy and may require Approval before it runs.
- The Skill Registry feeds the system prompt (names and descriptions only); Skill Load pulls bodies in later.
- Switching Active Profile never changes the Transcript or the loaded Skills.
- When the Active Profile fails, the Fallback Chain decides the next Active Profile; the switch is recorded in the Transcript.
