"""provider: all model traffic through one interface (openai-compatible, FakeProvider)."""

from moca.provider.fake import FakeProvider
from moca.provider.openai_compatible import OpenAICompatibleProvider
from moca.provider.types import (
    FAILOVER_TRIGGERS,
    AuthError,
    Done,
    FailoverCallback,
    Provider,
    ProviderError,
    ProviderEvent,
    ProviderRequest,
    ProviderStreamError,
    RateLimitError,
    ServerError,
    TextDelta,
    ToolCall,
    Usage,
)

__all__ = [
    "FAILOVER_TRIGGERS",
    "AuthError",
    "Done",
    "FailoverCallback",
    "FakeProvider",
    "OpenAICompatibleProvider",
    "Provider",
    "ProviderError",
    "ProviderEvent",
    "ProviderRequest",
    "ProviderStreamError",
    "RateLimitError",
    "ServerError",
    "TextDelta",
    "ToolCall",
    "Usage",
]
