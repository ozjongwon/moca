# moca: Architecture

Terms are defined in `CONTEXT.md`. Use cases (UC1..UC10) are in `BRIEF.md`.

## Principles

1. **Deep modules.** Each module exposes a small interface and hides its complexity. Other modules import only the module's public entry point.
2. **Skills are data.** No Skill-specific logic in the harness.
3. **One way in per concern.** All model traffic through the Provider interface; all side effects through Tools; all policy decisions through the Safety Policy.
4. **Transcript is truth.** Session state is derivable from the Transcript alone.

## Modules

```
cli  ->  session  ->  loop  ->  provider
                         |-->  tools  -->  sandbox
                         |-->  skills
                         |-->  safety
         session  ->  transcript
         session  ->  config
         session  ->  context
```

### config
Loads `config.yaml` (user-level `~/.moca/` then project-level `.moca/`, project wins). Resolves Model Profiles, the Fallback Chain, skill directories, Safety Policy and limits. Reads API keys from environment variables only.

Public interface: `load_config(cwd) -> Config`.

### provider
Hides all model API differences.

```
class Provider(Protocol):
    def stream(self, req: StreamRequest) -> Iterator[ProviderEvent]:
        """ProviderEvent: text delta | tool call | usage | done"""
```

Adapters: `openai-compatible` (covers OpenRouter, Ollama, DeepSeek, Z.ai, NVIDIA, Gemini's compat endpoint, many others) is the only real adapter in v1 — no Anthropic adapter. Adapters translate messages and tool schemas to and from a single internal format. Adding a Provider means adding one adapter file. `FakeProvider` implements the same interface with scripted responses and is the test seam (ADR-0001).

Failover: on auth error, rate limit or server error from the Active Profile, the loop walks the Fallback Chain in order; the first reachable profile becomes the Active Profile and the switch is recorded in the Transcript.

### tools
Each Tool is `{ name, description, input_schema, run(args, ctx) -> str }`.
v1 set: `read`, `write`, `edit`, `glob`, `grep`, `bash`, `ask_user`, `skill`.
The `skill` Tool performs a Skill Load by name (decided; see BRIEF open question 3).
Results are plain text, truncated with a marker past a size limit.

### sandbox
Runs `bash` Tool Calls. Default implementation: `bubblewrap` (installed on this host) with the project directory writable and the rest of the filesystem read-only; network off unless allowed in config. Alternative: a container. Enforces timeout and output cap.

Public interface: `run(command, opts) -> RunResult(exit_code, stdout, stderr, truncated)`.

### safety
Decides allow, ask or deny for each Tool Call using Safety Policy rules (tool name, path patterns, command patterns) plus the destructive-command denylist (code defaults, extendable via config). Returns a decision; the loop performs the prompt.

Public interface: `decide(tool_call, ctx) -> "allow" | "ask" | "deny"`.

### skills
- **Discovery:** scan configured directories for `*/SKILL.md`, parse frontmatter, build the Skill Registry.
- **Describe:** render names and descriptions into a block for the system prompt.
- **Load:** return a Skill's body (and a listing of its reference files) by name.
- **Invoke:** for `/name args`, produce the user-turn text that carries the Skill body and the args.

Public interface: `build_registry(dirs)`, `describe(registry)`, `load(registry, name)`, `invoke(registry, name, args)`.

### context
Finds and reads Context Files (`AGENTS.md`, `CONTEXT.md`, the repo's `docs/agents/*.md`) and returns text to include in the system prompt.

### transcript
Append-only JSONL file per Session under `~/.moca/sessions/` (user-level home, not project-local). Event types: `user`, `assistant`, `tool_call`, `tool_result`, `skill_load`, `model_switch`, `approval`, `guardrail`.

Public interface: `append(event)`, `replay(file) -> messages + state`.

### loop
Runs one Turn: build system prompt (base + Context Files + Skill descriptions), call Provider, execute Tool Calls through safety and tools, append events, repeat until the model stops or the Step cap hits. Enforces the Guardrails (failure-loop warn at 3 consecutive tool failures, hard-stop at 6; context-budget warning at 80% of the Active Profile's window). Handles cancel and Fallback Chain failover.

### session
Owns the Active Profile, Transcript and Registry for a run. Handles slash commands that are harness-level (`/model`, `/resume`, `/transcript`, `/quit`) and routes everything else that starts with `/` to Skill invocation.

### cli
Terminal I/O only: read input, render streaming output, show diffs, prompt for Approval. No logic that is not purely presentation.

## Data formats

`config.yaml` (shape):
```yaml
profiles:
  fast:    { provider: openai-compatible, base_url: "https://api.z.ai/api/paas/v4", model: "glm-5.3-flash", api_key_env: ZAI_API_KEY }
  careful: { provider: openai-compatible, base_url: "https://api.deepseek.com/v1", model: "deepseek-chat", api_key_env: DEEPSEEK_API_KEY }
default_profile: careful
fallback_chain: [fast, careful]        # tried in order on auth/429/5xx
skills:
  dirs: ["~/.moca/skills", ".moca/skills", "skills/"]   # vendored tree last
limits: { max_steps: 100, bash_timeout_s: 120, tool_output_chars: 20000,
          failure_warn: 3, failure_stop: 6, context_warn_pct: 80 }
safety:
  allow: ["read", "glob", "grep"]
  ask:   ["write", "edit", "bash"]
  deny_commands: ["rm -rf /", "sudo *", "git push --force*", "git reset --hard*"]
  extra_deny_patterns: []              # user extensions
sandbox: { kind: bubblewrap, network: false }
```

Skill folder:
```
skills/<name>/SKILL.md      # frontmatter: name, description; body: instructions
skills/<name>/<refs>.md     # optional, read on demand
```

## Key flows

**UC5, invoke a Skill:** cli passes `/tdd fix login bug` to session, session calls `skills.invoke`, which returns the user-turn text; session appends it to the Transcript as a `user` event with a `skill_load` event, then runs `loop`.

**UC7, switch model:** `/model careful` makes session validate the profile name, set Active Profile, append `model_switch`. Next Step calls the new Provider with the same messages.

**UC3, edit with approval:** loop receives an `edit` Tool Call, safety returns `ask`, cli shows the diff, user approves, tool runs, result goes back to the model.

**Failover:** provider raises ProviderError(auth|rate|server); loop walks fallback_chain, appends `model_switch` with reason, retries the Step on the first reachable profile.

## Directory layout

```
src/moca/
  cli/ session/ loop/ provider/ tools/ sandbox/ safety/ skills/ context/ transcript/ config/
  __main__.py
tests/
skills/               # vendored Matt Pocock skills (40) + VENDORED-NOTICE.md
.moca/                # project-level config, skills (gitignored: sessions if present)
# user-level home (all of moca's state lives here, survives across projects):
#   ~/.moca/config.yaml      profiles, fallback_chain, skills.dirs, safety, limits
#   ~/.moca/.env             API keys (chmod 600, env-var names referenced in config)
#   ~/.moca/skills/          user-level skills
#   ~/.moca/sessions/        ALL session Transcripts (JSONL), for every project

CONTEXT.md  BRIEF.md  ARCHITECTURE.md  AGENTS.md  GLOSSARY.md  docs/adr/
```

## Suggested Slices (for the ticket skill)

1. CLI prints a streamed reply from one Provider using a Model Profile from config.
2. Agent loop with `read`, `glob`, `grep` (UC2).
3. Transcript write and `--resume` (UC8).
4. `edit` and `write` with Safety Policy and Approval (UC3).
5. `bash` through the Sandbox (UC4).
6. Skill discovery, `/name` invocation (UC5).
7. `skill` Tool and prompt descriptions for Model-invoked Skills (UC6).
8. `/model` switching between OpenAI-compatible profiles (UC7).
9. Fallback Chain failover between profiles.
10. `/transcript` viewer (UC10).
11. Run Matt Pocock's engineering flow end to end on a sample repo (UC9), fix gaps.

Slices 1 to 6 are the minimum before the agent can build itself.
