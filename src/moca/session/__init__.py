"""session: owns the Active Profile, Transcript and Skill Registry for a run.

One Session = one continuous conversation in one project directory.
Transcripts are append-only JSONL under ~/.moca/sessions/ (ticket #5):
every turn appends user/assistant/tool_call/tool_result events, and
``moca --resume`` replays the latest transcript for this directory into a
live session (UC8).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from moca import transcript
from moca.config import DEFAULT_SKILLS_DIRS, Config, Limits, ModelProfile, resolve_api_key
from moca.context import collect
from moca.loop import (
    ApprovalEvent,
    GuardrailEvent,
    LoopEvent,
    StepFailure,
    ToolResultEvent,
    ToolStart,
    TurnResult,
    run_turn,
)
from moca.provider import (
    FAILOVER_TRIGGERS,
    Done,
    FakeProvider,
    OpenAICompatibleProvider,
    Provider,
    ProviderEvent,
    ProviderStreamError,
    TextDelta,
    Usage,
)
from moca.safety import SafetyPolicy
from moca.skills import Skill, build_registry, describe, invoke
from moca.tools import create_default_tools

_BASE_SYSTEM_PROMPT = "You are moca, a lightweight skills-first coding agent."

# Harness-level slash commands resolved before the Skill Registry
# (ARCHITECTURE.md session module). Currently /model (UC7) and /transcript
# (UC10).
_HARNESS_COMMANDS: frozenset[str] = frozenset({"model", "transcript"})

# The zero-network smoke profile: `provider: fake` in config.yaml.
_FAKE_SCRIPT: list[ProviderEvent] = [
    TextDelta(
        text="moca is running with the fake provider "
        "(no model configured — see ~/.moca/config.yaml)."
    ),
    Done(stop_reason="end_turn"),
]


def build_provider(profile: ModelProfile) -> tuple[Provider, list[str]]:
    """The Provider for a Model Profile, plus warnings the CLI should render."""
    if profile.provider == "fake":
        return FakeProvider(scripts=[list(_FAKE_SCRIPT)]), []
    warnings: list[str] = []
    api_key = resolve_api_key(profile)
    if not api_key:  # None or empty string both count as missing
        warnings.append(
            f"no API key found for env var {profile.api_key_env!r}; "
            "calls will fail with auth errors"
        )
    return (
        OpenAICompatibleProvider(
            base_url=profile.base_url or "",
            api_key=api_key,
            default_parameters=dict(profile.parameters),
        ),
        warnings,
    )


def _resolve_skill_dirs(dirs: list[str], project_dir: Path) -> list[str]:
    """Resolve skill dirs: ``~`` expands to home; relative paths resolve against the project dir."""
    resolved: list[str] = []
    for raw in dirs:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = project_dir / p
        resolved.append(str(p))
    return resolved


def _context_used_after(steps_usage: list[Usage]) -> int:
    """The transcript size the next Step will send: the last Step's input tokens.

    ``input_tokens`` is the full re-sent context on the final Step, so it is
    the figure the /model smaller-context warning (UC7) compares against a new
    profile's window. 0 when no Steps produced usage.
    """
    return steps_usage[-1].input_tokens if steps_usage else 0


class Session:
    """A conversation: history + Active Profile + Provider, driven turn by turn."""

    def __init__(
        self,
        profile: ModelProfile,
        provider: Provider,
        project_dir: Path,
        system_prompt: str = _BASE_SYSTEM_PROMPT,
        limits: Limits | None = None,
        safety: SafetyPolicy | None = None,
        config: Config | None = None,
        history: list[dict[str, str]] | None = None,
        skills_dirs: list[str] | None = None,
        context_used: int = 0,
    ) -> None:
        self.profile = profile
        self.provider = provider
        self.project_dir = project_dir
        self.config = config
        self.limits = limits if limits is not None else Limits()
        # Skill Registry: discover skills from the configured dirs (ticket #8 /
        # ticket #9). Relative dirs resolve against the project directory.
        dirs = _resolve_skill_dirs(
            skills_dirs if skills_dirs is not None else DEFAULT_SKILLS_DIRS,
            project_dir,
        )
        self.skills: dict[str, Skill] = build_registry(dirs)
        # Context Files are read once, at session start (spec: "loaded into the
        # system prompt at session start").
        blocks = collect(project_dir)
        skill_block = describe(self.skills)
        system = system_prompt
        if skill_block:
            system = system + "\n\n" + skill_block
        if blocks:
            system = system + "\n\n" + "\n\n".join(blocks)
        self._system_prompt = system
        # Replayed history (from a transcript via --resume) or empty for fresh.
        self.history: list[dict[str, str]] = list(history) if history is not None else []
        # Append-only transcript path for this project directory (ticket #5).
        self._transcript_path = transcript.session_path(project_dir)
        # Record the Active Profile in the transcript so ``--resume`` can
        # restore it (ticket #5: "Active Profile at close restored on resume").
        transcript.append(
            transcript.Event(
                type=transcript.MODEL_SWITCH,
                data={"profile": self.profile.name},
            ),
            self.project_dir,
        )
        self.tools = create_default_tools(
            project_dir=project_dir,
            tool_output_chars=self.limits.tool_output_chars,
            skills=self.skills,
        )
        # Safety Policy from config; defaults to ship-defaults when not given.
        self.safety = safety if safety is not None else SafetyPolicy()
        # The size of the context the next Step will send (input tokens of the
        # most recent Step). Seeds the /model smaller-context warning (UC7).
        # Recovered from the transcript on --resume (Transcript is truth);
        # updated to the last Step's input_tokens after each Turn.
        self.context_used = context_used

    def turn(
        self,
        user_text: str,
        on_event: Callable[[LoopEvent], None] | None = None,
        on_approval: Callable[[ApprovalEvent], bool] | None = None,
    ) -> TurnResult:
        """Run one Turn: append transcript events, agent loop, stream reply.

        Returns a ``TurnResult`` carrying the reply, step count, guardrail
        state and per-step token usage so the caller (e.g. the CLI) can render
        a status line derived from the Transcript / TurnResult rather than
        recomputing it (ticket #15).

        Records a ``user`` event, then every tool call/result as
        ``tool_call``/``tool_result`` events, and finally an ``assistant``
        event with the reply and per-step token usage. The transcript is the
        source of truth for ``--resume`` (Architecture principle 4).

        ``on_approval``, when provided, is called for each tool call the
        Safety Policy marks as ``ask``; returning ``True`` approves the
        change, ``False`` rejects it and reports rejection back to the model.

        Slash commands (``/name args``) perform a Skill Load: the Skill's body
        plus the args become the turn text, and a ``skill_load`` event is
        recorded in the transcript (UC5). Unknown skill names raise a helpful
        error listing close matches.
        """
        stripped = user_text.strip()
        if stripped.startswith("/"):
            result = self._run_slash_command(stripped, on_event=on_event, on_approval=on_approval)
            # Harness commands (/model, /transcript) return a plain string;
            # wrap it so every path yields a TurnResult.
            if isinstance(result, str):
                return TurnResult(reply=result, steps=0)
            return result

        transcript.append(
            transcript.Event(type=transcript.USER, data={"content": user_text}),
            self.project_dir,
        )

        def emit(event: LoopEvent) -> None:
            if on_event is not None:
                on_event(event)
            if isinstance(event, ToolStart):
                transcript.append(
                    transcript.Event(
                        type=transcript.TOOL_CALL,
                        data={"name": event.name, "arguments": event.arguments},
                    ),
                    self.project_dir,
                )
            elif isinstance(event, ToolResultEvent):
                transcript.append(
                    transcript.Event(
                        type=transcript.TOOL_RESULT,
                        data={
                            "name": event.name,
                            "result": event.result,
                            "is_error": event.is_error,
                        },
                    ),
                    self.project_dir,
                )
            elif isinstance(event, ApprovalEvent):
                transcript.append(
                    transcript.Event(
                        type=transcript.APPROVAL,
                        data={
                            "name": event.name,
                            "arguments": event.arguments,
                            "diff": event.diff,
                            "approved": event.approved,
                        },
                    ),
                    self.project_dir,
                )
            elif isinstance(event, GuardrailEvent):
                transcript.append(
                    transcript.Event(
                        type=transcript.GUARDRAIL,
                        data={
                            "kind": event.kind,
                            "message": event.message,
                        },
                    ),
                    self.project_dir,
                )

        self.history.append({"role": "user", "content": user_text})
        # Failover: the loop owns the failover *mechanism* (ARCHITECTURE.md:
        # "loop ... Handles cancel and Fallback Chain failover"). Session owns
        # the stateful part: walking config.fallback_chain, building each
        # candidate's provider, recording model_switch with the failure reason,
        # and switching the Active Profile. Reachability is proven by the
        # loop actually re-running the Step on each replacement provider.
        config = self.config
        chain = config.fallback_chain if config is not None else []
        # Profiles that already failed this turn; never re-attempted, so the
        # chain walk always terminates (loop-owned retry via on_failover).
        tried: set[str] = {self.profile.name}

        def on_failover(error: ProviderStreamError) -> Provider | None:
            """Walk the fallback chain for the first reachable provider."""
            if not isinstance(error, FAILOVER_TRIGGERS):
                return None
            for name in chain:
                if name in tried:
                    continue
                if config is None or name not in config.profiles:
                    continue
                candidate = config.profiles[name]
                try:
                    built, _ = build_provider(candidate)
                except Exception:
                    # Can't even build this profile; mark tried and move on.
                    tried.add(name)
                    continue
                previous_name = self.profile.name
                self.profile = candidate
                self.provider = built
                transcript.append(
                    transcript.Event(
                        type=transcript.MODEL_SWITCH,
                        data={
                            "profile": candidate.name,
                            "previous": previous_name,
                            "reason": "failover",
                            "failure_reason": error.reason(),
                        },
                    ),
                    self.project_dir,
                )
                tried.add(name)
                return built
            # Chain exhausted: no reachable profile.
            return None

        try:
            result = run_turn(
                user_text=user_text,
                system=self._system_prompt,
                history=[dict(m) for m in self.history[:-1]],
                provider=self.provider,
                model=lambda: self.profile.model or "",
                tools=self.tools,
                safety=self.safety,
                max_steps=self.limits.max_steps,
                on_event=emit,
                on_approval=on_approval,
                on_failover=on_failover,
                project_dir=self.project_dir,
                failure_warn=self.limits.failure_warn,
                failure_stop=self.limits.failure_stop,
                context_warn_pct=self.limits.context_warn_pct,
                context_window=self.profile.context_window,
            )
        except StepFailure as exc:
            # Only failover-triggering errors walk the chain (handled inside
            # run_turn via on_failover). Connection failures and tool/model
            # noise propagate unchanged (ticket #3 contract preserved).
            raise exc.error from exc
        reply = result.reply
        self.history.append({"role": "assistant", "content": reply})

        # Record the assistant event with per-step token usage (ticket #5).
        # Each usage entry carries its own step number so replay() can derive
        # per-Step usage from the transcript alone.
        usage = [
            {
                "step": index + 1,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
            }
            for index, u in enumerate(result.steps_usage)
        ]
        transcript.append(
            transcript.Event(
                type=transcript.ASSISTANT,
                step=result.steps,
                data={"content": reply, "usage": usage},
            ),
            self.project_dir,
        )
        # Track the transcript size the next Step will send: the input tokens
        # of the last Step (the full context re-sent), which is what the /model
        # smaller-context warning (UC7) compares against a new window.
        self.context_used = _context_used_after(result.steps_usage)
        return result

    def _run_skill_turn(
        self,
        user_text: str,
        on_event: Callable[[LoopEvent], None] | None = None,
        on_approval: Callable[[ApprovalEvent], bool] | None = None,
    ) -> TurnResult:
        """Run a ``/name args`` turn as a Skill Load (UC5).

        The Skill body plus the args become the turn text; a ``skill_load``
        event is recorded in the transcript. The turn then runs through the
        normal loop so the model can act on the loaded skill. Unknown skill
        names raise KeyError with close matches.
        """
        # Strip the leading slash; everything after the name is the args.
        rest = user_text[1:].strip()
        if not rest:
            return TurnResult(reply="error: empty skill invocation — use /<name> [args]", steps=0)
        name, _, args = rest.partition(" ")
        try:
            turn_text = invoke(self.skills, name, args)
        except KeyError as exc:
            return TurnResult(reply=str(exc), steps=0)

        transcript.append(
            transcript.Event(
                type=transcript.USER,
                data={"content": user_text},
            ),
            self.project_dir,
        )
        transcript.append(
            transcript.Event(
                type=transcript.SKILL_LOAD,
                data={"skill": name, "arguments": args},
            ),
            self.project_dir,
        )

        self.history.append({"role": "user", "content": turn_text})
        try:
            result = run_turn(
                user_text=turn_text,
                system=self._system_prompt,
                history=[dict(m) for m in self.history[:-1]],
                provider=self.provider,
                model=lambda: self.profile.model or "",
                tools=self.tools,
                safety=self.safety,
                max_steps=self.limits.max_steps,
                on_event=on_event,
                on_approval=on_approval,
                project_dir=self.project_dir,
                failure_warn=self.limits.failure_warn,
                failure_stop=self.limits.failure_stop,
                context_warn_pct=self.limits.context_warn_pct,
                context_window=self.profile.context_window,
            )
        except StepFailure as exc:
            raise exc.error from exc
        reply = result.reply
        self.history.append({"role": "assistant", "content": reply})

        usage = [
            {
                "step": index + 1,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
            }
            for index, u in enumerate(result.steps_usage)
        ]
        transcript.append(
            transcript.Event(
                type=transcript.ASSISTANT,
                step=result.steps,
                data={"content": reply, "usage": usage},
            ),
            self.project_dir,
        )
        self.context_used = _context_used_after(result.steps_usage)
        return result

    def _run_slash_command(
        self,
        stripped: str,
        on_event: Callable[[LoopEvent], None] | None = None,
        on_approval: Callable[[ApprovalEvent], bool] | None = None,
    ) -> str | TurnResult:
        """Dispatch a ``/command args`` line to harness slash commands or skills.

        ``/model <profile>`` is a harness-level slash command: it validates the
        profile name, switches the Active Profile, appends ``model_switch``,
        and preserves the transcript and loaded skills (UC7). Everything else
        starting with ``/`` routes to Skill invocation (UC5).

        Precedence: harness-level names (currently only ``model``) are resolved
        *before* the Skill Registry, as ARCHITECTURE.md's ``session`` module
        requires ("handles slash commands that are harness-level (/model ...)").
        A Skill literally named ``model`` would therefore be shadowed; the
        reserved names are a fixed, documented set, so this is intentional.
        """
        rest = stripped[1:].strip()
        if not rest:
            return "error: empty command — use /<command> [args]"

        name, _, args = rest.partition(" ")

        # Harness-level slash commands (ARCHITECTURE.md session module).
        if name in _HARNESS_COMMANDS:
            if name == "transcript":
                return self._handle_transcript(args.strip())
            return self._handle_model_switch(args.strip())

        return self._run_skill_turn(stripped, on_event=on_event, on_approval=on_approval)

    def _handle_model_switch(self, profile_name: str) -> str:
        """Switch the Active Profile mid-Session (UC7).

        Validates the profile name against ``config.profiles``. Unknown names
        list available ones. On success: sets the Active Profile, rebuilds the
        Provider, appends ``model_switch`` to the transcript, preserves history
        and loaded skills, and warns before the next Step when the new
        profile's context window is smaller than current transcript usage.
        """
        config = self.config
        if config is None:
            return "error: /model is not available without config"

        # Unknown profile names list available ones (UC7).
        if profile_name not in config.profiles:
            known = sorted(config.profiles)
            return (
                f"error: unknown profile '{profile_name}'. "
                f"Known profiles: {', '.join(known) or 'none'}"
            )

        new_profile = config.profiles[profile_name]
        if new_profile == self.profile:
            return f"already on profile '{profile_name}'"

        # Smaller-context warning: if the new profile's context window is
        # smaller than the transcript's current size (the input tokens the
        # next Step would send), warn before the next Step. ``None`` or 0
        # windows can't warn.
        warning: str | None = None
        if (
            new_profile.context_window is not None
            and new_profile.context_window > 0
            and self.context_used > new_profile.context_window
        ):
            warning = (
                f"[moca] warning: switching to '{profile_name}' "
                f"({new_profile.context_window} token context window) while the "
                f"transcript is ~{self.context_used} tokens — the new "
                f"profile's window is smaller than current usage. Consider "
                f"resuming in a fresh session."
            )

        # Build the new Provider *before* mutating session state: if
        # build_provider raised, the Session would otherwise be left on the
        # new profile with the old Provider and no model_switch recorded.
        new_provider, warnings = build_provider(new_profile)

        # Switch the Active Profile. History, transcript, and loaded skills
        # are preserved (UC7).
        previous_name = self.profile.name
        self.profile = new_profile
        self.provider = new_provider
        transcript.append(
            transcript.Event(
                type=transcript.MODEL_SWITCH,
                data={
                    "profile": self.profile.name,
                    "previous": previous_name,
                    "reason": "user",
                },
            ),
            self.project_dir,
        )

        out: list[str] = []
        if warning:
            out.append(warning)
        for w in warnings:
            out.append(f"[moca] warning: {w}")
        out.append(f"switched to profile '{profile_name}'")
        return "\n".join(out)

    def _handle_transcript(self, args: str) -> str:
        """Render this Session's transcript in readable form (UC10).

        Replays the transcript for this project directory and renders every
        event type using CONTEXT.md vocabulary: user/assistant messages,
        tool calls with arguments and truncated results, skill loads,
        model switches (from -> to and reason), approvals (decision) and
        guardrails. Prints "(no transcript events yet)" when empty.
        """
        path = transcript.session_path(self.project_dir)
        events = transcript.read_events(path)
        return transcript.render(events, project_dir=self.project_dir)

    def banner(self) -> str:
        """Startup line: Active Profile name and skills-discovered count."""
        return f"Active profile: {self.profile.name} | skills: {len(self.skills)}"
