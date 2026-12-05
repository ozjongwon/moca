"""Wire types for the Provider seam: events, requests, and errors.

One internal format; adapters translate to and from it. All model traffic in
moca flows through ``Provider.stream`` (ADR-0001, one way in per concern).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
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

    def reason(self) -> str:
        """Short failover reason for this error type, or a fallback by class name."""
        return self.__class__.__name__.lower()


class AuthError(ProviderError):
    """401/403 — key rejected. Triggers Fallback Chain walk."""

    def reason(self) -> str:
        return "auth"


class RateLimitError(ProviderError):
    """429 — triggers Fallback Chain walk."""

    def reason(self) -> str:
        return "rate_limit"


class ServerError(ProviderError):
    """5xx — triggers Fallback Chain walk."""

    def reason(self) -> str:
        return "server"


# ProviderError subclasses that trigger a Fallback Chain walk (CONTEXT.md /
# ARCHITECTURE.md: auth, rate-limit, server errors). Other ProviderError
# subclasses (tool/model noise) and plain ProviderStreamError do not.
FAILOVER_TRIGGERS: tuple[type[ProviderError], ...] = (AuthError, RateLimitError, ServerError)

# Callback invoked by the loop when a failover-triggering error breaks a Step.
# Returns a replacement Provider (first reachable in the chain) or None when
# the chain is exhausted.
FailoverCallback = Callable[[ProviderStreamError], Provider | None]
