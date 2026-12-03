"""Wire types for the Provider seam: events, requests, and errors.

One internal format; adapters translate to and from it. All model traffic in
moca flows through ``Provider.stream`` (ADR-0001, one way in per concern).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

Message = dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON string, passed through untouched


@dataclass(frozen=True)
class Done:
    stop_reason: str | None
    usage: Usage | None = None


@dataclass(frozen=True)
class ProviderRequest:
    model: str
    system: str
    messages: Sequence[Message]
    tools: Sequence[Mapping[str, Any]] = ()
    parameters: Mapping[str, object] = field(default_factory=dict[str, object])


ProviderEvent = TextDelta | ToolCall | Done


@runtime_checkable
class Provider(Protocol):
    def stream(self, req: ProviderRequest) -> Iterator[ProviderEvent]: ...


class ProviderStreamError(Exception):
    """The stream itself broke (connection, decode); the step failed."""


class ProviderError(ProviderStreamError):
    """Provider refused or failed the request: auth, rate limit, server error."""


class AuthError(ProviderError):
    """401/403 — key rejected. Triggers Fallback Chain walk."""


class RateLimitError(ProviderError):
    """429 — triggers Fallback Chain walk."""


class ServerError(ProviderError):
    """5xx — triggers Fallback Chain walk."""


class UnknownProfileError(Exception):
    """A profile name is not in the registry."""
