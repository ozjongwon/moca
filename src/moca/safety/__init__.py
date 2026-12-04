"""safety: decide(tool_call, ctx) -> allow | ask | deny for every Tool Call.

The three-way Safety Policy from config; the loop performs the prompt for
``ask`` decisions. Path patterns let the user scope allow/ask/deny decisions
per path (e.g. allow edits under ``src/`` but ask for anything under ``docs/``).
For ``bash``, the destructive-command denylist (``deny_commands`` plus
user ``extra_deny_patterns``) forces ``deny`` before anything runs.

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
# Bash commands that are always denied (BRIEF UC4, extendable via config).
# Defaults cover force-push, reset --hard, clean, branch -D, rm -rf (root).
DEFAULT_DENY_COMMANDS: frozenset[str] = frozenset(
    {
        "rm -rf /",
        "sudo *",
        "git push --force*",
        "git reset --hard*",
        "git clean*",
        "git branch -D*",
    }
)


@dataclass(frozen=True)
class ToolContext:
    """Carried into every Tool Call — what the safety policy needs about this turn."""

    project_dir: object  # kept minimal; the harness grows context per slice


@dataclass(frozen=True)
class SafetyPolicy:
    """Per-tool decisions plus per-path overrides and a command denylist.

    Unconfigured tools ask. Path patterns on a tool override its tool-level
    decision for matching paths. Deny wins over allow.
    """

    allowed_tools: frozenset[str] = field(default=DEFAULT_ALLOWED_TOOLS)
    ask_tools: frozenset[str] = field(default_factory=frozenset)  # type: ignore[reportUnknownVariableType]
    denied_tools: frozenset[str] = field(default=DEFAULT_DENIED_TOOLS)
    # Bash command patterns that are always denied (destructive-command
    # denylist). ``extra_deny_patterns`` from config are appended.
    deny_commands: frozenset[str] = field(default=DEFAULT_DENY_COMMANDS)
    # Tool-level path overrides: name -> {"allow": [...patterns], "deny": [...patterns]}.
    path_rules: dict[str, dict[str, list[str]]] = field(  # type: ignore[reportUnknownVariableType]
        default_factory=dict
    )

    def decide(self, tool_call: ToolCall, ctx: ToolContext) -> str:
        """Return allow/ask/deny for this Tool Call, honouring path rules."""

        # Tool-level baseline decision.
        if tool_call.name in self.denied_tools:
            return DENY
        if tool_call.name in self.allowed_tools:
            decision = ALLOW
        elif tool_call.name in self.ask_tools:
            decision = ASK
        else:
            decision = ASK

        # Bash destructive-command denylist (BRIEF UC4).
        if tool_call.name == "bash":
            command = _command_from_call(tool_call)
            if command is not None and _command_denied(command, self):
                return DENY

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


def _command_from_call(tool_call: ToolCall) -> str | None:
    """Extract the command argument from a ``bash`` tool call, if any."""

    try:
        parsed: Any = json.loads(tool_call.arguments)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not tool_call.arguments.strip():
        return None
    command = cast(dict[str, object], parsed).get("command")
    if isinstance(command, str) and command:
        return command
    return None


def _command_denied(command: str, policy: SafetyPolicy) -> bool:
    """Return True when ``command`` matches a deny pattern.

    Patterns work as fnmatch globs (``sudo *``) and bare patterns are also
    matched as prefixes (``rm -rf /`` denies ``rm -rf /tmp/x``).
    """
    return any(
        fnmatch.fnmatch(command, pattern) or command.startswith(pattern.rstrip("*"))
        for pattern in (*policy.deny_commands,)
    )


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
