"""openai-compatible adapter: real SSE parsing over httpx.MockTransport, zero network."""

import json
from typing import Any

import httpx
import pytest

from moca.provider import (
    AuthError,
    Done,
    OpenAICompatibleProvider,
    ProviderEvent,
    ProviderRequest,
    ProviderStreamError,
    RateLimitError,
    ServerError,
    TextDelta,
    ToolCall,
    Usage,
)

Captured = dict[str, Any]


def sse(chunks: list[dict[str, Any]]) -> bytes:
    lines = [f"data: {json.dumps(chunk)}" for chunk in chunks]
    lines.append("data: [DONE]")
    return ("\n\n".join(lines) + "\n\n").encode()


def handler_factory(captured: Captured, respond: httpx.Response):
    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return respond

    return handler


def make_provider(captured: Captured, respond: httpx.Response) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        api_key="sk-test",
        transport=httpx.MockTransport(handler_factory(captured, respond)),
    )


def make_request() -> ProviderRequest:
    return ProviderRequest(
        model="test-model",
        system="You are moca.",
        messages=[{"role": "user", "content": "hi"}],
    )


def text_chunks() -> list[dict[str, Any]]:
    return [
        {"choices": [{"delta": {"content": "Hel"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
    ]


def test_posts_chat_completions_with_stream_and_auth_header() -> None:
    captured: Captured = {}
    provider = make_provider(captured, httpx.Response(200, content=sse(text_chunks())))
    list(provider.stream(make_request()))

    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer sk-test"
    body: dict[str, Any] = captured["body"]
    assert body["model"] == "test-model"
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["messages"][0] == {"role": "system", "content": "You are moca."}
    assert body["messages"][1] == {"role": "user", "content": "hi"}


def test_content_deltas_and_done_with_usage() -> None:
    captured: Captured = {}
    provider = make_provider(captured, httpx.Response(200, content=sse(text_chunks())))
    events: list[ProviderEvent] = list(provider.stream(make_request()))

    assert events == [
        TextDelta(text="Hel"),
        TextDelta(text="lo"),
        Done(stop_reason="stop", usage=Usage(input_tokens=5, output_tokens=2)),
    ]


def test_tool_call_deltas_are_joined_and_emitted() -> None:
    captured: Captured = {}
    chunks: list[dict[str, Any]] = [
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "read", "arguments": '{"pa'},
                            }
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'th": "a.py"}'}}]}}
            ]
        },
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    ]
    provider = make_provider(captured, httpx.Response(200, content=sse(chunks)))
    events = list(provider.stream(make_request()))

    assert events == [
        ToolCall(id="call_1", name="read", arguments='{"path": "a.py"}'),
        Done(stop_reason="tool_calls", usage=None),
    ]


def test_401_raises_auth_error() -> None:
    captured: Captured = {}
    provider = make_provider(captured, httpx.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(AuthError):
        list(provider.stream(make_request()))


def test_429_raises_rate_limit_error() -> None:
    captured: Captured = {}
    provider = make_provider(captured, httpx.Response(429, json={"error": {}}))
    with pytest.raises(RateLimitError):
        list(provider.stream(make_request()))


def test_500_raises_server_error() -> None:
    captured: Captured = {}
    provider = make_provider(captured, httpx.Response(500, text="boom"))
    with pytest.raises(ServerError):
        list(provider.stream(make_request()))


def test_unreachable_host_raises_provider_stream_error() -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    provider = OpenAICompatibleProvider(
        base_url="https://unreachable.test/v1",
        api_key="sk-test",
        transport=httpx.MockTransport(unreachable),
    )
    with pytest.raises(ProviderStreamError):
        list(provider.stream(make_request()))


def test_profile_parameters_are_merged_into_request_body() -> None:
    captured: Captured = {}
    provider = OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        api_key="sk-test",
        default_parameters={"temperature": 0.2},
        transport=httpx.MockTransport(
            handler_factory(captured, httpx.Response(200, content=sse(text_chunks())))
        ),
    )
    req = ProviderRequest(
        model="m",
        system="s",
        messages=[{"role": "user", "content": "hi"}],
        parameters={"temperature": 0.7, "max_tokens": 100},
    )
    list(provider.stream(req))
    # per-request parameters override the profile defaults
    assert captured["body"]["temperature"] == 0.7
    assert captured["body"]["max_tokens"] == 100
