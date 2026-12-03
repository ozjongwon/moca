"""FakeProvider: scripted responses through the Provider protocol. The test seam."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from moca.provider.types import (
    Done,
    ProviderEvent,
    ProviderRequest,
    ProviderStreamError,
    TextDelta,
    Usage,
)


class FakeProvider:
    """Yields pre-scripted event lists, one per stream() call, and records requests.

    The last script repeats once the list is exhausted, so a session can run
    arbitrarily many turns against one provider in tests.
    """

    def __init__(
        self,
        scripts: Sequence[Sequence[ProviderEvent]] = (),
        errors: Sequence[ProviderStreamError] = (),
    ) -> None:
        self._scripts: list[Sequence[ProviderEvent]] = list(scripts)
        self._errors: list[ProviderStreamError] = list(errors)
        self.requests: list[ProviderRequest] = []

    def stream(self, req: ProviderRequest) -> Iterator[ProviderEvent]:
        self.requests.append(req)
        if self._errors:
            raise self._errors.pop(0)
        if not self._scripts:
            raise AssertionError("FakeProvider.stream called with no scripts queued")
        script = self._scripts.pop(0) if len(self._scripts) > 1 else self._scripts[0]
        yield from list(script)


def default_done() -> Done:
    return Done(stop_reason="end_turn", usage=Usage(input_tokens=0, output_tokens=0))


def text_script(*chunks: str) -> list[ProviderEvent]:
    """A script that streams the given chunks as text, then Done."""
    events: list[ProviderEvent] = [TextDelta(text=c) for c in chunks]
    events.append(default_done())
    return events
