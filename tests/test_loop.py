"""Loop seam: the agent loop driven by FakeProvider — zero network.

Per the spec's testing decisions, these tests assert externally observable
behavior — dispatch order, message shape fed back to the model, step-cap
message — never internal call graphs.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from moca.loop import run_turn
from moca.provider import Done, FakeProvider, ProviderEvent, TextDelta, ToolCall
from moca.safety import ALLOW, SafetyPolicy
from moca.tools import ToolContext, create_default_tools

PROFILE_MODEL = "fake-model"


def make_loop(
    tmp_path: Path,
    scripts: list[list[ProviderEvent]],
    max_steps: int = 100,
):
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "src").mkdir(exist_ok=True)
    (project / "src" / "app.py").write_text("value = 41\n")
    provider = FakeProvider(scripts=scripts)
    tools = create_default_tools(project_dir=project)
    return provider, tools, project


def script(*events: ProviderEvent) -> list[ProviderEvent]:
    return list(events)


def done() -> Done:
    return Done(stop_reason="end_turn")


def tool_call(id: str, name: str, **args: Any) -> ToolCall:
    import json

    return ToolCall(id=id, name=name, arguments=json.dumps(args))


class TestFullExchange:
    def test_tool_result_is_fed_back_to_the_model(self, tmp_path: Path) -> None:
        provider, tools, project = make_loop(
            tmp_path,
            scripts=[
                script(
                    tool_call("t1", "read", path="src/app.py"),
                    done(),
                ),
                script(TextDelta(text="it sets value to 41"), done()),
            ],
        )
        result = run_turn(
            user_text="what sets value?",
            system="You are moca.",
            history=[],
            project_dir=project,
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=100,
        )
        # Turn 2's request contains the tool call + its result as messages.
        second = provider.requests[1]
        roles = [m["role"] for m in second.messages]
        assert roles == ["user", "assistant", "tool"]
        # Wire shape: the openai-compatible adapter reads dicts of id/name/arguments.
        assert second.messages[1]["tool_calls"][0]["name"] == "read"
        assert second.messages[2]["tool_call_id"] == "t1"
        assert "value = 41" in second.messages[2]["content"]
        assert result.reply == "it sets value to 41"

    def test_multiple_steps_until_model_stops(self, tmp_path: Path) -> None:
        provider, tools, project = make_loop(
            tmp_path,
            scripts=[
                script(tool_call("t1", "glob", pattern="**/*.py"), done()),
                script(tool_call("t2", "grep", pattern="value"), done()),
                script(TextDelta(text="answer"), done()),
            ],
        )
        result = run_turn(
            user_text="q",
            system="s",
            history=[],
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=100,
            project_dir=project,
        )
        assert len(provider.requests) == 3
        assert result.reply == "answer"
        assert result.steps == 3

    def test_plain_text_reply_is_one_step(self, tmp_path: Path) -> None:
        provider, tools, project = make_loop(
            tmp_path, scripts=[script(TextDelta(text="hi"), done())]
        )
        result = run_turn(
            user_text="hello",
            system="s",
            history=[],
            project_dir=project,
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=100,
        )
        assert result.reply == "hi"
        assert result.steps == 1


class TestStepCap:
    def test_cap_stops_loop_with_message(self, tmp_path: Path) -> None:
        provider, tools, project = make_loop(
            tmp_path,
            # Every script repeats: the model always wants another tool call.
            scripts=[script(tool_call("t1", "read", path="src/app.py"), done())],
        )
        result = run_turn(
            user_text="q",
            system="s",
            history=[],
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=3,
            project_dir=project,
        )
        assert len(provider.requests) == 3  # ran exactly max_steps steps
        assert result.stopped_at_cap
        assert "step limit" in result.reply.lower()
        assert "3" in result.reply

    def test_cap_is_configurable(self, tmp_path: Path) -> None:
        provider, tools, project = make_loop(
            tmp_path,
            scripts=[script(tool_call("t1", "read", path="src/app.py"), done())],
        )
        result = run_turn(
            user_text="q",
            system="s",
            history=[],
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=1,
            project_dir=project,
        )
        assert len(provider.requests) == 1
        assert result.stopped_at_cap


class TestSafety:
    def test_deny_returns_error_result_without_running(self, tmp_path: Path) -> None:
        calls: list[str] = []

        def spy_run(args: Mapping[str, Any], ctx: ToolContext) -> str:
            calls.append(str(args))
            return "ran!"

        from moca.tools import Tool

        spy = Tool(
            name="bash",
            description="run shell",
            input_schema={"type": "object", "properties": {}},
            run=spy_run,
        )
        from moca.tools import ToolRegistry

        tools = ToolRegistry(tools=[spy], max_output_chars=1000)
        policy = SafetyPolicy(allowed_tools=frozenset({"read"}), denied_tools=frozenset({"bash"}))
        provider = FakeProvider(
            scripts=[
                script(tool_call("t1", "bash", command="echo hi"), done()),
                script(TextDelta(text="ok then"), done()),
            ]
        )
        result = run_turn(
            user_text="q",
            system="s",
            history=[],
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=policy,
            max_steps=10,
            project_dir=tmp_path,
        )
        second = provider.requests[1]
        tool_msg = second.messages[2]
        assert "not allowed" in tool_msg["content"].lower()
        assert tool_msg["tool_call_id"] == "t1"
        assert result.reply == "ok then"

    def test_read_only_tools_allowed_by_default_policy(self, tmp_path: Path) -> None:
        from moca.provider.types import ToolCall
        from moca.safety import ToolContext

        policy = SafetyPolicy()
        ctx = ToolContext(project_dir=".")
        for name in ("read", "glob", "grep"):
            assert policy.decide(ToolCall(id="t1", name=name, arguments="{}"), ctx) == ALLOW


class TestEvents:
    def test_events_emitted_per_step(self, tmp_path: Path) -> None:
        provider, tools, _project = make_loop(
            tmp_path,
            scripts=[
                script(
                    TextDelta(text="thinking"),
                    tool_call("t1", "read", path="src/app.py"),
                    done(),
                ),
                script(TextDelta(text="final"), done()),
            ],
        )
        events: list[Any] = []
        run_turn(
            user_text="q",
            system="s",
            history=[],
            provider=provider,
            model=PROFILE_MODEL,
            tools=tools,
            safety=SafetyPolicy(),
            max_steps=10,
            on_event=events.append,
        )
        kinds = [type(e).__name__ for e in events]
        assert kinds.count("StepStart") == 2
        assert kinds.count("StepEnd") == 2
        assert "ToolStart" in kinds
        assert "ToolResultEvent" in kinds
