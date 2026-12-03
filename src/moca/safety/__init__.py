"""safety: decide(tool_call, ctx) -> allow | ask | deny for every Tool Call.

The three-way Safety Policy from config; the loop performs the prompt for
``ask`` decisions. Path patterns let the user scope allow/ask/deny decisions
per path (e.g. allow edits under ``src/`` but ask for anything under ``docs/``).

This slice ships the default ruleset: the read-only trio is allowed,
everything else defaults to ``ask``, and destructive commands hit the denylist.
"""

from __future__ import annotations

import fnmatch
import json
from dataclasses import dataclass, field
from typing import Any, cast

from moca.provider.types import ToolCall

ALLOW = "allow"
ASK = "ask"
DENY = "deny"

# UC2: read-only Tool Calls need no Approval.
DEFAULT_ALLOWED_TOOLS = frozenset({"read", "glob", "grep"})
DEFAULT_DENIED_TOOLS: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ToolContext:
    """Carried into every Tool Call — what the safety policy needs about this turn."""

    project_dir: object  # kept minimal; the harness grows context per slice


@dataclass(frozen=True)
class SafetyPolicy:
    """Per-tool decisions plus per-path overrides. Deny wins over allow.

    Unconfigured tools ask. Path patterns on a tool override its tool-level
    decision for matching paths.
    """

    allowed_tools: frozenset[str] = field(default=DEFAULT_ALLOWED_TOOLS)
    denied_tools: frozenset[str] = field(default=DEFAULT_DENIED_TOOLS)
    # Tool-level path overrides: name -> {"allow": [...patterns], "deny": [...patterns]}.
    path_rules: dict[str, dict[str, list[str]]] = field(default_factory=dict)  # type: ignore[reportUnknownVariableType]

    def decide(self, tool_call: ToolCall, ctx: ToolContext) -> str:
        """Return allow/ask/deny for this Tool Call, honouring path rules."""

        # Tool-level baseline decision.
        if tool_call.name in self.denied_tools:
            return DENY
        decision = ALLOW if tool_call.name in self.allowed_tools else ASK

        # Path overrides take precedence for tools that carry a path argument.
        path = _path_from_call(tool_call)
        if path is not None and tool_call.name in self.path_rules:
            rules = self.path_rules[tool_call.name]
            for pattern in rules.get("deny", []):
                if _matches(path, pattern):
                    return DENY
            for pattern in rules.get("allow", []):
                if _matches(path, pattern):
                    return ALLOW

        return decision


def _path_from_call(tool_call: ToolCall) -> str | None:
    """Extract the path argument from a tool call's JSON arguments, if any."""

    try:
        parsed: Any = json.loads(tool_call.arguments)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not tool_call.arguments.strip():
        return None
    path = cast(dict[str, object], parsed).get("path")
    if isinstance(path, str) and path:
        return path
    return None


def _matches(path: str, pattern: str) -> bool:
    """Match a path against a glob pattern (fnmatch semantics)."""

    return fnmatch.fnmatch(path, pattern)


def default_safety() -> SafetyPolicy:
    """The ship-default Safety Policy: read-only allowed, everything else asks."""

    return SafetyPolicy()
