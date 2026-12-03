"""provider: all model traffic through one interface (openai-compatible, FakeProvider)."""

from moca.provider.fake import FakeProvider
from moca.provider.openai_compatible import OpenAICompatibleProvider
from moca.provider.types import (
    AuthError,
    Done,
    Provider,
    ProviderError,
    ProviderEvent,
    ProviderRequest,
    ProviderStreamError,
    RateLimitError,
    ServerError,
    TextDelta,
    ToolCall,
    UnknownProfileError,
    Usage,
)

__all__ = [
    "AuthError",
    "Done",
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
    "UnknownProfileError",
    "Usage",
]
