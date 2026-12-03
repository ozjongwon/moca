"""FakeProvider: the scripted test seam — same protocol, zero network."""

import pytest

from moca.provider import (
    Done,
    FakeProvider,
    ProviderEvent,
    ProviderRequest,
    ProviderStreamError,
    TextDelta,
    ToolCall,
    Usage,
)


def scripted_events() -> list[ProviderEvent]:
    return [
        TextDelta(text="Hello"),
        TextDelta(text=" world"),
        Done(stop_reason="end_turn", usage=Usage(input_tokens=3, output_tokens=2)),
    ]


def make_request() -> ProviderRequest:
    return ProviderRequest(
        model="fake-model",
        system="You are moca.",
        messages=[{"role": "user", "content": "hi"}],
    )


def test_yields_scripted_events_in_order() -> None:
    provider = FakeProvider(scripts=[scripted_events()])
    events = list(provider.stream(make_request()))
    assert events == scripted_events()


def test_each_call_consumes_the_next_script() -> None:
    provider = FakeProvider(scripts=[scripted_events(), [TextDelta(text="second")]])
    assert list(provider.stream(make_request())) == scripted_events()
    assert list(provider.stream(make_request())) == [TextDelta(text="second")]


def test_last_script_repeats_when_scripts_exhausted() -> None:
    provider = FakeProvider(scripts=[[TextDelta(text="only")]])
    list(provider.stream(make_request()))
    assert list(provider.stream(make_request())) == [TextDelta(text="only")]


def test_records_requests_for_later_assertions() -> None:
    provider = FakeProvider(scripts=[scripted_events()])
    req = make_request()
    list(provider.stream(req))
    assert provider.requests == [req]


def test_scripted_error_propagates() -> None:
    provider = FakeProvider(errors=[ProviderStreamError("boom")])
    with pytest.raises(ProviderStreamError, match="boom"):
        list(provider.stream(make_request()))


def test_tool_call_event_carries_name_and_arguments() -> None:
    provider = FakeProvider(
        scripts=[[ToolCall(id="t1", name="read", arguments='{"path": "a.py"}')]]
    )
    events = list(provider.stream(make_request()))
    tool_call = events[0]
    assert isinstance(tool_call, ToolCall)
    assert tool_call.name == "read"
    assert tool_call.arguments == '{"path": "a.py"}'
