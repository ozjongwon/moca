"""session: owns the Active Profile, Transcript and Skill Registry for a run.

One Session = one continuous conversation in one project directory. v1 scope
(ticket #3): resolve the Active Profile, stream turns through the Provider,
carry Context Files in the system prompt. Transcripts and skills arrive in
later slices.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from moca.config import ModelProfile
from moca.context import collect
from moca.provider import Done, Provider, ProviderRequest, TextDelta

_BASE_SYSTEM_PROMPT = "You are moca, a lightweight skills-first coding agent."


class Session:
    """A conversation: history + Active Profile + Provider, driven turn by turn."""

    def __init__(
        self,
        profile: ModelProfile,
        provider: Provider,
        project_dir: Path,
        system_prompt: str = _BASE_SYSTEM_PROMPT,
    ) -> None:
        self.profile = profile
        self.provider = provider
        self.project_dir = project_dir
        self._system_prompt = system_prompt
        self.history: list[dict[str, str]] = []

    def turn(self, user_text: str, on_text: Callable[[str], None] | None = None) -> str:
        """Run one Turn: send history, stream the reply, return the full text.

        ``on_text`` receives each text delta as it arrives, so a caller can
        render the reply while the Session still owns the loop and history.
        """
        self.history.append({"role": "user", "content": user_text})
        request = ProviderRequest(
            model=self.profile.model or "",
            system=self._build_system_prompt(),
            messages=list(self.history),
        )
        reply_chunks: list[str] = []
        for event in self.provider.stream(request):
            if isinstance(event, TextDelta):
                reply_chunks.append(event.text)
                if on_text is not None:
                    on_text(event.text)
            elif isinstance(event, Done):
                break
            # ToolCall handling arrives with the agent loop (ticket #4).
        reply = "".join(reply_chunks)
        self.history.append({"role": "assistant", "content": reply})
        return reply

    def _build_system_prompt(self) -> str:
        blocks = collect(self.project_dir)
        if not blocks:
            return self._system_prompt
        return self._system_prompt + "\n\n" + "\n\n".join(blocks)

    def banner(self) -> str:
        """Startup line: Active Profile name and skills-discovered count."""
        skills_count = 0  # skill discovery lands with ticket #8
        return f"Active profile: {self.profile.name} | skills: {skills_count}"
