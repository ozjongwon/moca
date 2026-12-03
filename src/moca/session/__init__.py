"""session: owns the Active Profile, Transcript and Skill Registry for a run.

One Session = one continuous conversation in one project directory. v1 scope
(ticket #3): resolve the Active Profile, build its Provider, stream turns,
carry Context Files (collected at session start) in the system prompt.
Transcripts, tools and skills arrive in later slices.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from moca.config import Limits, ModelProfile, resolve_api_key
from moca.context import collect
from moca.loop import LoopEvent, StepFailure, run_turn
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
        self.history: list[dict[str, str]] = []
        self.tools = create_default_tools(
            project_dir=project_dir, tool_output_chars=self.limits.tool_output_chars
        )
        self.safety = SafetyPolicy()

    def turn(self, user_text: str, on_event: Callable[[LoopEvent], None] | None = None) -> str:
        """Run one Turn: agent loop with tool execution, then stream the reply.

        ``on_event`` receives loop events (text deltas and per-step/tool
        markers). Tool execution is handled inside the loop and its results are
        fed back to the model for further steps until the model stops or the
        step cap hits (ticket #4).
        """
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
                on_event=on_event,
                project_dir=self.project_dir,
            )
        except StepFailure as exc:
            # Keep the cli boundary stable: provider stream errors surface as
            # ProviderStreamError (ticket #3 contract preserved).
            raise exc.error from exc
        reply = result.reply
        self.history.append({"role": "assistant", "content": reply})
        return reply

    def banner(self) -> str:
        """Startup line: Active Profile name and skills-discovered count."""
        skills_count = 0  # skill discovery lands with ticket #8
        return f"Active profile: {self.profile.name} | skills: {skills_count}"
