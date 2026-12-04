"""loop: runs one Turn — provider calls, tool execution, guardrails.

One Turn = user message -> Steps until the model stops or the Step cap hits.
A Step = one model call plus the Tool Calls it requested and their results.
Read-only calls run without Approval (Safety Policy decides allow).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from moca.provider import (
    Provider,
    ProviderRequest,
    ProviderStreamError,
    TextDelta,
    ToolCall,
    Usage,
)
from moca.safety import ASK, DENY
from moca.tools import ToolContext, ToolRegistry

StepCapMessage = (
    "[moca] reached the step limit ({max_steps} steps) for this turn — "
    "stopping here. Ask me to continue if you want more."
)


@dataclass(frozen=True)
class StepStart:
    step: int


@dataclass(frozen=True)
class StepEnd:
    step: int


@dataclass(frozen=True)
class ToolStart:
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolResultEvent:
    name: str
    result: str
    is_error: bool


@dataclass
class ApprovalEvent:
    name: str
    arguments: str
    diff: str
    approved: bool = False


LoopEvent = StepStart | StepEnd | ToolStart | ToolResultEvent | TextDelta | ApprovalEvent


@dataclass
class TurnResult:
    reply: str
    steps: int
    stopped_at_cap: bool = False
    steps_usage: list[Usage] = field(default_factory=list[Usage])


@dataclass
class StepFailure(Exception):
    """A provider error mid-step; carries what was accumulated so far."""

    error: ProviderStreamError
    reply_chunks: list[str] = field(default_factory=list[str])
    tool_messages: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])


def _assistant_message(content: str, tool_calls: Sequence[ToolCall]) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in tool_calls
        ]
    return msg


def _tool_message(call_id: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _parse_arguments(raw: str) -> dict[str, Any]:
    try:
        parsed: Any = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return {}
    return cast(dict[str, Any], parsed) if isinstance(parsed, dict) else {}


def run_turn(
    user_text: str,
    system: str,
    history: Sequence[Mapping[str, Any]],
    provider: Provider,
    model: str,
    tools: ToolRegistry,
    safety: Any,
    max_steps: int = 100,
    on_event: Callable[[LoopEvent], None] | None = None,
    on_approval: Callable[[ApprovalEvent], bool] | None = None,
    project_dir: Path | None = None,
) -> TurnResult:
    """Run one Turn to completion. Returns the reply text and step count.

    Raises StepFailure when the provider stream breaks mid-turn; the caller
    (Session) decides what to persist.
    """

    def _noop(event: LoopEvent) -> None:
        return None

    emit = on_event or _noop
    messages: list[dict[str, Any]] = [
        *(dict(m) for m in history),
        {"role": "user", "content": user_text},
    ]
    reply_chunks: list[str] = []
    steps = 0
    stopped_at_cap = False
    result_usage: list[Usage] = []
    tool_ctx = ToolContext(project_dir=project_dir or Path("."))

    while True:
        if steps >= max_steps:
            stopped_at_cap = True
            cap_note = StepCapMessage.format(max_steps=max_steps)
            reply_chunks.append(cap_note)
            steps += 1
            emit(StepStart(step=steps))
            emit(StepEnd(step=steps))
            break
        steps += 1
        emit(StepStart(step=steps))

        request = ProviderRequest(
            model=model,
            system=system,
            messages=list(messages),
            tools=tools.specs(),
        )
        # Model call — may raise ProviderStreamError (propagates as StepFailure
        # via the except below).
        pending_calls: list[ToolCall] = []
        step_text: list[str] = []
        step_usage: Usage | None = None
        try:
            for event in provider.stream(request):
                if isinstance(event, TextDelta):
                    reply_chunks.append(event.text)
                    step_text.append(event.text)
                    emit(event)  # stream text deltas to the caller (e.g. CLI)
                elif isinstance(event, ToolCall):
                    pending_calls.append(event)
                else:  # Done — the only remaining ProviderEvent variant
                    step_usage = event.usage
                    break
        except ProviderStreamError as exc:
            raise StepFailure(error=exc, reply_chunks=reply_chunks) from exc

        messages.append(_assistant_message("".join(step_text), pending_calls))
        if step_usage is not None:
            result_usage.append(step_usage)
        else:
            # Per-Step token usage is always recorded; default to zero usage
            # when the provider emitted no usage chunk.
            result_usage.append(Usage(input_tokens=0, output_tokens=0))
        if not pending_calls:
            emit(StepEnd(step=steps))
            break

        # Tool Calls: consult the Safety Policy, then execute or refuse.
        # Each call is handled in order: an ``ask`` decision pauses for the
        # caller's Approval before anything is written.
        for call in pending_calls:
            decision = safety.decide(call, tool_ctx)
            emit(ToolStart(name=call.name, arguments=call.arguments))
            args = _parse_arguments(call.arguments)
            if decision == DENY:
                result_text = f"error: tool '{call.name}' is not allowed by the Safety Policy"
                is_error = True
                emit(ToolResultEvent(name=call.name, result=result_text, is_error=True))
                messages.append(_tool_message(call.id, result_text))
                continue
            if decision == ASK:
                # Request Approval: show a diff preview, then apply or reject.
                # Nothing is written before Approval unless the policy allows.
                diff = _preview(tools, call.name, args, tool_ctx)
                approval = ApprovalEvent(
                    name=call.name,
                    arguments=call.arguments,
                    diff=diff,
                )
                # Let the caller (e.g. CLI) render the diff and decide. The
                # event is mutated with the decision *before* it is emitted,
                # so the transcript always records the final approved value
                # (ARCHITECTURE.md principle 4: "Transcript is truth").
                approved = bool(on_approval and on_approval(approval))
                approval.approved = approved
                emit(approval)
                if not approved:
                    result_text = f"error: tool '{call.name}' rejected by user"
                    is_error = True
                    emit(ToolResultEvent(name=call.name, result=result_text, is_error=True))
                    messages.append(_tool_message(call.id, result_text))
                    continue
            result_text = tools.dispatch(call.name, args, tool_ctx)
            is_error = result_text.startswith("error: ")
            emit(ToolResultEvent(name=call.name, result=result_text, is_error=is_error))
            messages.append(_tool_message(call.id, result_text))

        emit(StepEnd(step=steps))

    return TurnResult(
        reply="".join(reply_chunks),
        steps=steps,
        stopped_at_cap=stopped_at_cap,
        steps_usage=result_usage,
    )


def _preview(tools: ToolRegistry, name: str, args: dict[str, Any], ctx: ToolContext) -> str:
    """Return the diff a modifying tool would produce, without applying it.

    Returns an error string when the tool has no preview or is unknown.
    """
    try:
        tool = tools[name]
    except KeyError:
        return f"error: unknown tool '{name}'"
    if tool.preview is None:
        return f"error: tool '{name}' has no preview"
    try:
        return tool.preview(args, ctx)
    except Exception as exc:  # surface preview failures as text
        return f"error: preview failed for '{name}': {exc}"
