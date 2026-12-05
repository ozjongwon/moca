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
    FAILOVER_TRIGGERS,
    FailoverCallback,
    Provider,
    ProviderRequest,
    ProviderStreamError,
    TextDelta,
    ToolCall,
    Usage,
)
from moca.safety import ASK, DENY
from moca.tools import ToolContext, ToolRegistry

# Callback invoked by the loop when a failover-triggering error breaks a Step.
# Returns a replacement Provider (first reachable in the chain) or None when
# the chain is exhausted.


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


@dataclass(frozen=True)
class GuardrailEvent:
    """A guardrail signal emitted by the loop (failure-loop or context budget)."""

    kind: str  # "failure_warn" | "failure_stop" | "context_warn" | "context_stop"
    message: str


LoopEvent = (
    StepStart | StepEnd | ToolStart | ToolResultEvent | TextDelta | ApprovalEvent | GuardrailEvent
)


@dataclass
class TurnResult:
    reply: str
    steps: int
    stopped_at_cap: bool = False
    stopped_by_guardrail: bool = False
    guardrail_message: str | None = None
    steps_usage: list[Usage] = field(default_factory=list[Usage])
    # Consecutive tool failures at turn end (failure-loop guardrail state).
    # 0 when no failures or the count was reset by a non-error result.
    consecutive_failures: int = 0

    @property
    def total_input_tokens(self) -> int:
        return sum(u.input_tokens for u in self.steps_usage)

    @property
    def total_output_tokens(self) -> int:
        return sum(u.output_tokens for u in self.steps_usage)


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
    model: str | Callable[[], str],
    tools: ToolRegistry,
    safety: Any,
    max_steps: int = 100,
    on_event: Callable[[LoopEvent], None] | None = None,
    on_approval: Callable[[ApprovalEvent], bool] | None = None,
    on_failover: FailoverCallback | None = None,
    project_dir: Path | None = None,
    *,
    failure_warn: int = 3,
    failure_stop: int = 6,
    context_warn_pct: int = 80,
    context_window: int | None = None,
) -> TurnResult:
    """Run one Turn to completion. Returns the reply text and step count.

    Raises StepFailure when the provider stream breaks mid-turn; the caller
    (Session) decides what to persist.

    Guardrails (both append a ``GuardrailEvent`` to the transcript via
    ``on_event``):
      * Failure-loop: count consecutive tool failures (tool results that are
        errors). Inject a warning into context at ``failure_warn`` and
        hard-stop the session at ``failure_stop``.
      * Context budget: track usage from provider usage events; print a
        warning at ``context_warn_pct`` of the Active Profile's window and
        stop gracefully when exceeded.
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
    stopped_by_guardrail = False
    result_usage: list[Usage] = []
    tool_ctx = ToolContext(project_dir=project_dir or Path("."))
    # Guardrail state (reset per Turn).
    consecutive_failures = 0
    failure_warned = False
    context_used = 0  # total input+output tokens used so far this turn
    context_warned = False
    guardrail_fired: GuardrailEvent | None = None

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

        # Resolve model fresh each Step so a failover-driven profile switch
        # inside ``on_failover`` (which mutates session.profile) is picked up
        # by the retried Step instead of reusing the stale model name.
        model_name = model() if callable(model) else model
        request = ProviderRequest(
            model=model_name,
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
            # Failover: on a failover-triggering error, ask the caller for a
            # replacement provider (first reachable in the fallback chain) and
            # retry the same Step on it. The caller (Session) owns the chain
            # walk, transcript recording and provider building; the loop owns
            # the failover *mechanism* (ARCHITECTURE.md: loop handles failover).
            # steps is already incremented for this attempt, so a retry reuses
            # the same step number (no double-count toward max_steps).
            if on_failover is not None and isinstance(exc, FAILOVER_TRIGGERS):
                replacement = on_failover(exc)
                if replacement is not None:
                    # A failed step's partial text must not leak into the
                    # retried step on the replacement provider.
                    provider = replacement
                    reply_chunks.clear()
                    step_text.clear()
                    steps -= 1
                    continue
            raise StepFailure(error=exc, reply_chunks=reply_chunks) from exc

        messages.append(_assistant_message("".join(step_text), pending_calls))
        if step_usage is not None:
            result_usage.append(step_usage)
        else:
            # Per-Step token usage is always recorded; default to zero usage
            # when the provider emitted no usage chunk.
            result_usage.append(Usage(input_tokens=0, output_tokens=0))
        effective_usage = result_usage[-1]
        # Context-budget guardrail: track usage from provider usage events.
        context_used += effective_usage.input_tokens + effective_usage.output_tokens
        if context_window is not None and context_window > 0:
            pct = (context_used / context_window) * 100
            if pct >= context_warn_pct:
                if not context_warned:
                    context_warned = True
                    msg = (
                        f"[moca] context budget warning: {context_used}/{context_window} "
                        f"tokens used ({pct:.0f}% of the Active Profile's window). "
                        "Consider resuming in a fresh session."
                    )
                    emit(GuardrailEvent(kind="context_warn", message=msg))
                if pct >= 100:
                    # Graceful stop — not a mid-Step API truncation failure.
                    stopped_by_guardrail = True
                    guardrail_fired = GuardrailEvent(
                        kind="context_stop",
                        message=(
                            "[moca] context budget exceeded — stopping gracefully. "
                            "Resume in a fresh session to continue."
                        ),
                    )
                    emit(guardrail_fired)
                    break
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
            elif decision == ASK:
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
                else:
                    result_text = tools.dispatch(call.name, args, tool_ctx)
                    is_error = result_text.startswith("error: ")
                    emit(ToolResultEvent(name=call.name, result=result_text, is_error=is_error))
                    messages.append(_tool_message(call.id, result_text))
            else:
                result_text = tools.dispatch(call.name, args, tool_ctx)
                is_error = result_text.startswith("error: ")
                emit(ToolResultEvent(name=call.name, result=result_text, is_error=is_error))
                messages.append(_tool_message(call.id, result_text))

            # Failure-loop guardrail: count consecutive tool failures. A tool
            # result that is an error (DENY, user rejection, or a tool-run
            # error) increments the count; any non-error result resets it.
            if is_error:
                consecutive_failures += 1
            else:
                consecutive_failures = 0
            if consecutive_failures >= failure_warn and not failure_warned:
                # Inject a warning the model can see, so it can self-correct.
                failure_warned = True
                warn_msg = (
                    f"[moca] warning: {consecutive_failures} consecutive tool failures. "
                    "Try a different approach before continuing."
                )
                messages.append({"role": "user", "content": warn_msg})
                emit(GuardrailEvent(kind="failure_warn", message=warn_msg))
            if consecutive_failures >= failure_stop:
                # Hard-stop: runaway sessions end visibly instead of burning tokens.
                stopped_by_guardrail = True
                guardrail_fired = GuardrailEvent(
                    kind="failure_stop",
                    message=(
                        f"[moca] {consecutive_failures} consecutive tool failures — "
                        "hard-stopping this turn. Take a fresh look at the task."
                    ),
                )
                emit(guardrail_fired)
                break

        emit(StepEnd(step=steps))
        # A hard-stop (failure_stop or context_stop) ends the whole turn —
        # break out of the while loop (the inner ``for`` already broke).
        if guardrail_fired is not None and guardrail_fired.kind.endswith("_stop"):
            break

    return TurnResult(
        reply="".join(reply_chunks),
        steps=steps,
        stopped_at_cap=stopped_at_cap,
        stopped_by_guardrail=stopped_by_guardrail,
        guardrail_message=guardrail_fired.message if guardrail_fired else None,
        steps_usage=result_usage,
        consecutive_failures=consecutive_failures,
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
