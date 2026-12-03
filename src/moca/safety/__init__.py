"""safety: decide(tool_call, ctx) -> allow | ask | deny for every Tool Call.

The three-way Safety Policy from config; the loop performs the prompt for
``ask`` decisions. This slice ships the default ruleset: the read-only trio
is allowed, everything else defaults to ``ask`` (and the loop, without a
prompter yet, treats ``ask`` as denied-but-reported).
"""

from __future__ import annotations

from dataclasses import dataclass, field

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
    """Per-tool decisions. Deny wins over allow; unconfigured tools ask."""

    allowed_tools: frozenset[str] = field(default=DEFAULT_ALLOWED_TOOLS)
    denied_tools: frozenset[str] = field(default=DEFAULT_DENIED_TOOLS)

    def decide(self, tool_call: ToolCall, ctx: ToolContext) -> str:
        if tool_call.name in self.denied_tools:
            return DENY
        if tool_call.name in self.allowed_tools:
            return ALLOW
        return ASK
