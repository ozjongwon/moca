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
from moca.config import Limits, ModelProfile, resolve_api_key
from moca.context import collect
from moca.loop import (
    ApprovalEvent,
    GuardrailEvent,
    LoopEvent,
    StepFailure,
    ToolResultEvent,
    ToolStart,
    run_turn,
)
from moca.provider import (
    Done,
    FakeProvider,
    OpenAICompatibleProvider,
    Provider,
    ProviderEvent,
    TextDelta,
)
from moca.safety import SafetyPolicy
from moca.tools import create_default_tools

_BASE_SYSTEM_PROMPT = "You are moca, a lightweight skills-first coding agent."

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
        history: list[dict[str, str]] | None = None,
    ) -> None:
        self.profile = profile
        self.provider = provider
        self.project_dir = project_dir
        self.limits = limits if limits is not None else Limits()
        # Context Files are read once, at session start (spec: "loaded into the
        # system prompt at session start").
        blocks = collect(project_dir)
        self._system_prompt = (
            system_prompt if not blocks else system_prompt + "\n\n" + "\n\n".join(blocks)
        )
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
            project_dir=project_dir, tool_output_chars=self.limits.tool_output_chars
        )
        # Safety Policy from config; defaults to ship-defaults when not given.
        self.safety = safety if safety is not None else SafetyPolicy()

    def turn(
        self,
        user_text: str,
        on_event: Callable[[LoopEvent], None] | None = None,
        on_approval: Callable[[ApprovalEvent], bool] | None = None,
    ) -> str:
        """Run one Turn: append transcript events, agent loop, stream reply.

        Records a ``user`` event, then every tool call/result as
        ``tool_call``/``tool_result`` events, and finally an ``assistant``
        event with the reply and per-step token usage. The transcript is the
        source of truth for ``--resume`` (Architecture principle 4).

        ``on_approval``, when provided, is called for each tool call the
        Safety Policy marks as ``ask``; returning ``True`` approves the
        change, ``False`` rejects it and reports rejection back to the model.
        """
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
        try:
            result = run_turn(
                user_text=user_text,
                system=self._system_prompt,
                history=[dict(m) for m in self.history[:-1]],
                provider=self.provider,
                model=self.profile.model or "",
                tools=self.tools,
                safety=self.safety,
                max_steps=self.limits.max_steps,
                on_event=emit,
                on_approval=on_approval,
                project_dir=self.project_dir,
                failure_warn=self.limits.failure_warn,
                failure_stop=self.limits.failure_stop,
                context_warn_pct=self.limits.context_warn_pct,
                context_window=self.profile.context_window,
            )
        except StepFailure as exc:
            # Keep the cli boundary stable: provider stream errors surface as
            # ProviderStreamError (ticket #3 contract preserved).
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
        return reply

    def banner(self) -> str:
        """Startup line: Active Profile name and skills-discovered count."""
        skills_count = 0  # skill discovery lands with ticket #8
        return f"Active profile: {self.profile.name} | skills: {skills_count}"
