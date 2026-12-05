"""transcript: append-only JSONL sessions under ~/.moca/sessions/; replay for --resume.

Every event is one JSON object per line, appended only — never rewritten or
deleted. The transcript is the source of truth for `moca --resume` (UC8):
``replay()`` derives the full session state (messages + Active Profile) from
the transcript alone (Architecture principle 4).

Event types: user, assistant, tool_call, tool_result, skill_load, model_switch,
approval, guardrail. Per-Step token usage is recorded on the assistant event
that closes the step.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

SESSIONS_DIR = Path.home() / ".moca" / "sessions"

# Event types (CONTEXT.md / ARCHITECTURE.md)
USER = "user"
ASSISTANT = "assistant"
TOOL_CALL = "tool_call"
TOOL_RESULT = "tool_result"
SKILL_LOAD = "skill_load"
MODEL_SWITCH = "model_switch"
APPROVAL = "approval"
GUARDRAIL = "guardrail"


_EMPTY_EVENT_DATA: dict[str, object] = {}


@dataclass(frozen=True)
class Event:
    """One append-only transcript event."""

    type: str
    step: int | None = None
    data: dict[str, object] = field(default_factory=lambda: _EMPTY_EVENT_DATA.copy())


def session_path(project_dir: Path) -> Path:
    """Path to the transcript file keyed by the resolved project directory.

    Hashing keeps the filename filesystem-safe and stable across renames.
    """
    key = hashlib.sha256(str(project_dir.resolve()).encode("utf-8")).hexdigest()[:16]
    return SESSIONS_DIR / f"{key}.jsonl"


def append(event: Event, project_dir: Path) -> None:
    """Append one event to the session's transcript (append-only)."""
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = session_path(project_dir)
    line = json.dumps(
        {"type": event.type, "step": event.step, "data": event.data},
        ensure_ascii=False,
    )
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def replay(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Derive messages + session state from a transcript file alone.

    Returns ``(messages, state)`` where ``messages`` is a list of
    ``{"role": "user"|"assistant", "content": str}`` suitable for feeding
    back into a ProviderRequest, and ``state`` holds the restored Active
    Profile name (or ``None``) plus any ``model_switch`` records.

    A missing or empty file yields fresh (empty) state — resuming with no
    prior session is not an error.
    """
    messages: list[dict[str, Any]] = []
    state: dict[str, Any] = {
        "active_profile": None,
        "model_switches": [],
        # The size of the context the next Step will send, derived from the
        # most recent assistant event's last per-Step usage entry (input
        # tokens = the full transcript re-sent on that Step). 0 for a fresh
        # session. Used by the /model smaller-context warning (UC7) so it is
        # recovered on --resume rather than tracked out of band.
        "context_used": 0,
    }

    if not path.is_file():
        return messages, state

    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            obj = cast(dict[str, Any], json.loads(line))
            etype = obj.get("type")
            data = cast(dict[str, Any], obj.get("data") or {})
            if etype == USER:
                messages.append({"role": "user", "content": data.get("content", "")})
            elif etype == ASSISTANT:
                messages.append({"role": "assistant", "content": data.get("content", "")})
                # The last Step's input_tokens is the transcript size the next
                # Step will send — the figure the context-window warning needs.
                usage = cast(list[Any], data.get("usage") or [])
                if usage:
                    last = cast(dict[str, Any], usage[-1])
                    state["context_used"] = int(last.get("input_tokens") or 0)
            elif etype == MODEL_SWITCH:
                profile = data.get("profile")
                if profile is not None:
                    state["active_profile"] = profile
                state["model_switches"].append(data)

    return messages, state


def read_events(path: Path) -> list[dict[str, Any]]:
    """Read every event from a transcript file, in order (empty if missing)."""
    events: list[dict[str, Any]] = []
    if not path.is_file():
        return events
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            events.append(cast(dict[str, Any], json.loads(line)))
    return events


_RESULT_TRUNCATE = 120  # chars shown for a tool result before truncation


def truncate_result(text: str) -> str:
    """Truncate a tool result for readable transcript display."""
    if len(text) <= _RESULT_TRUNCATE:
        return text
    return text[:_RESULT_TRUNCATE] + f" … ({len(text)} chars total)"


def render_event(etype: str, data: dict[str, Any]) -> str:
    """Render one transcript event to a readable line (UC10 vocabulary)."""
    if etype == USER:
        return f"[user] {data.get('content', '')}"
    if etype == ASSISTANT:
        content = str(data.get("content", ""))
        usage_raw = cast(list[dict[str, Any]] | None, data.get("usage")) or []
        usage = usage_raw
        usage_str = ""
        if usage:
            last = usage[-1]
            usage_str = f"  (in={last.get('input_tokens', 0)} out={last.get('output_tokens', 0)})"
        return f"[assistant] {content}{usage_str}"
    if etype == TOOL_CALL:
        return f"[tool_call] {data.get('name', '')}({data.get('arguments', '')})"
    if etype == TOOL_RESULT:
        name = data.get("name", "")
        result = truncate_result(str(data.get("result", "")))
        tag = " [error]" if data.get("is_error") else ""
        return f"[tool_result] {name} -> {result}{tag}"
    if etype == SKILL_LOAD:
        return f"[skill_load] skill={data.get('skill', '')} arguments={data.get('arguments', '')!r}"
    if etype == MODEL_SWITCH:
        profile = data.get("profile", "")
        previous = data.get("previous")
        reason = data.get("reason")
        failure_reason = data.get("failure_reason")
        if previous is not None:
            line = f"[model_switch] {previous} -> {profile}"
        else:
            line = f"[model_switch] Active profile: {profile}"
        parts: list[str] = []
        if reason:
            parts.append(f"reason={reason}")
        if failure_reason:
            parts.append(f"failure_reason={failure_reason}")
        if parts:
            line += " (" + ", ".join(parts) + ")"
        return line
    if etype == APPROVAL:
        name = data.get("name", "")
        approved = data.get("approved", False)
        return f"[approval] {name} -> approved={approved}"
    if etype == GUARDRAIL:
        return f"[guardrail] {data.get('kind', '')}: {data.get('message', '')}"
    return f"[{etype}] {data}"


def render(events: list[dict[str, Any]], project_dir: Path | None = None) -> str:
    """Render transcript events into human-readable text (UC10).

    Covers every event type — user, assistant, tool_call, tool_result,
    skill_load, model_switch, approval, guardrail — using CONTEXT.md
    vocabulary throughout. Tool results are truncated with a clear marker;
    model switches show from -> to and reason; approvals show the decision.
    """
    if not events:
        return "(no transcript events yet)"
    target = project_dir if project_dir is not None else Path(".")
    lines: list[str] = [f"Transcript for {target} — {len(events)} event(s)", ""]
    current_step: int | None = None
    for event in events:
        etype = cast(str, event.get("type") or "")
        data = cast(dict[str, Any], event.get("data") or {})
        step = event.get("step")
        if step is not None and step != current_step:
            current_step = step
            lines.append(f"--- Step {step} ---")
        lines.append(render_event(etype, data))
    return "\n".join(lines)
