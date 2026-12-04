"""openai-compatible adapter: chat-completions over httpx with SSE streaming.

The only real adapter in v1 (covers OpenRouter, Ollama, DeepSeek, Z.ai, NVIDIA,
Gemini's compat endpoint). Translates the internal event format to and from the
OpenAI chat-completions wire format.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any, cast

import httpx

from moca.provider.types import (
    AuthError,
    Done,
    Message,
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

_STATUS_ERRORS: dict[int, type[ProviderError]] = {
    401: AuthError,
    403: AuthError,
    429: RateLimitError,
}


def _error_for_status(status_code: int) -> type[ProviderError]:
    if status_code in _STATUS_ERRORS:
        return _STATUS_ERRORS[status_code]
    if status_code >= 500:
        return ServerError
    return ProviderError


class OpenAICompatibleProvider:
    """One instance per Model Profile; constructed with base_url + api_key."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        default_parameters: Mapping[str, Any] | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 120.0,
    ) -> None:
        headers = {"Accept": "text/event-stream"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        # The endpoint this provider talks to (public for diagnostics / model
        # switching: two profiles on different base URLs must differ here).
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )
        self._default_parameters = dict(default_parameters or {})

    def stream(self, req: ProviderRequest) -> Iterator[ProviderEvent]:
        body = self._build_body(req)
        try:
            with self._client.stream("POST", "/chat/completions", json=body) as resp:
                if resp.status_code >= 400:
                    detail = _read_error_detail(resp)
                    raise _error_for_status(resp.status_code)(detail)
                yield from _iter_sse_events(resp)
        except httpx.HTTPError as exc:
            raise ProviderStreamError(f"connection failed: {exc}") from exc

    def _build_body(self, req: ProviderRequest) -> dict[str, Any]:
        messages: list[Message] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        for msg in req.messages:
            out: dict[str, Any]
            role = msg["role"]
            if role == "assistant" and msg.get("tool_calls"):
                tool_calls: list[dict[str, Any]] = []
                for raw_tc in msg["tool_calls"]:
                    tc = cast(dict[str, Any], raw_tc)
                    tool_calls.append(
                        {
                            "id": tc.get("id", ""),
                            "type": "function",
                            "function": {
                                "name": tc.get("name", ""),
                                "arguments": tc.get("arguments", "{}"),
                            },
                        }
                    )
                out = {
                    "role": "assistant",
                    "content": msg.get("content") or None,
                    "tool_calls": tool_calls,
                }
            elif role == "tool":
                out = {
                    "role": "tool",
                    "tool_call_id": msg["tool_call_id"],
                    "content": msg.get("content") or "",
                }
            else:
                out = {"role": role, "content": msg.get("content") or ""}
            messages.append(out)

        if req.tools:
            body_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("input_schema", {}),
                    },
                }
                for t in req.tools
            ]
        else:
            body_tools = None

        body: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "stream": True,
            # Most OpenAI-compatible endpoints only emit usage chunks with this.
            "stream_options": {"include_usage": True},
        }
        if body_tools is not None:
            body["tools"] = body_tools
        body.update(self._default_parameters)
        body.update(req.parameters)
        return body


def _read_error_detail(resp: httpx.Response) -> str:
    try:
        payload = json.loads(resp.read().decode())
        message = payload.get("error", {}).get("message", "")
        if message:
            return str(message)
    except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        pass
    return f"HTTP {resp.status_code}"


def _iter_sse_events(resp: httpx.Response) -> Iterator[ProviderEvent]:
    """Yield moca events from an OpenAI-compatible SSE stream."""
    tool_calls: dict[int, dict[str, Any]] = {}
    finish_reason: str | None = None
    usage: Usage | None = None

    for data in _iter_sse_data(resp):
        if data == "[DONE]":
            break
        try:
            chunk: dict[str, Any] = json.loads(data)
        except json.JSONDecodeError:
            continue

        usage_raw: dict[str, Any] | None = chunk.get("usage")
        if usage_raw is not None:
            usage = Usage(
                input_tokens=int(usage_raw.get("prompt_tokens") or 0),
                output_tokens=int(usage_raw.get("completion_tokens") or 0),
            )

        choices: list[Any] = list(chunk.get("choices") or [])
        if not choices:
            continue
        choice: dict[str, Any] = choices[0]
        if choice.get("finish_reason"):
            finish_reason = str(choice["finish_reason"])

        delta: dict[str, Any] = choice.get("delta") or {}
        if delta.get("content"):
            yield TextDelta(text=str(delta["content"]))

        raw_tool_calls: list[Any] = list(delta.get("tool_calls") or [])
        for tc_raw in raw_tool_calls:
            tc: dict[str, Any] = tc_raw
            index = int(tc.get("index", 0))
            slot = tool_calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
            if tc.get("id"):
                slot["id"] = str(tc["id"])
            function: dict[str, Any] = tc.get("function") or {}
            if function.get("name"):
                slot["name"] = str(function["name"])
            if function.get("arguments"):
                slot["arguments"] += str(function["arguments"])

        if finish_reason is not None:
            for index in sorted(tool_calls):
                slot = tool_calls[index]
                yield ToolCall(
                    id=slot["id"] or f"call_{index}",
                    name=slot["name"],
                    arguments=slot["arguments"] or "{}",
                )
            tool_calls.clear()
            yield Done(stop_reason=finish_reason, usage=usage)
            finish_reason = None
            usage = None


def _iter_sse_data(resp: httpx.Response) -> Iterator[str]:
    """Yield the data payload of each SSE event, handling CRLF and multi-line data."""
    buffer: list[str] = []
    for line in resp.iter_lines():
        line = line.rstrip("\r")
        if line == "":
            if buffer:
                yield "\n".join(buffer)
                buffer = []
        elif line.startswith("data:"):
            buffer.append(line[len("data:") :].lstrip())
    if buffer:
        yield "\n".join(buffer)
