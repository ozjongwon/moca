"""Safety seam: decide(tool_call, ctx) -> allow | ask | deny for every Tool Call."""

from moca.provider.types import ToolCall
from moca.safety import ALLOW, ASK, DENY, SafetyPolicy, ToolContext

CTX = ToolContext(project_dir=".")


def test_read_only_tools_are_allowed() -> None:
    policy = SafetyPolicy()
    for name in ("read", "glob", "grep"):
        assert policy.decide(ToolCall(id="t1", name=name, arguments="{}"), CTX) == ALLOW


def test_unconfigured_tools_default_to_ask() -> None:
    policy = SafetyPolicy()
    for name in ("write", "bash", "skill"):
        assert policy.decide(ToolCall(id="t1", name=name, arguments="{}"), CTX) == ASK


def test_denied_tools_are_denied() -> None:
    policy = SafetyPolicy(denied_tools=frozenset({"bash"}))
    assert policy.decide(ToolCall(id="t1", name="bash", arguments="{}"), CTX) == DENY


def test_config_lists_override_defaults() -> None:
    policy = SafetyPolicy(allowed_tools=frozenset({"bash"}))
    assert policy.decide(ToolCall(id="t1", name="bash", arguments="{}"), CTX) == ALLOW


def test_decision_matrix() -> None:
    cases: list[tuple[frozenset[str], frozenset[str], str, str]] = [
        (frozenset({"read"}), frozenset({"read"}), "read", DENY),  # deny wins over allow
        (frozenset({"read", "bash"}), frozenset(), "bash", ALLOW),
    ]
    for allowed, denied, tool, expected in cases:
        assert (
            SafetyPolicy(allowed_tools=allowed, denied_tools=denied).decide(
                ToolCall(id="t1", name=tool, arguments="{}"), CTX
            )
            == expected
        )
