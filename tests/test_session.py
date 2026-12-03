"""Session end-to-end with FakeProvider: the ticket's zero-network acceptance test."""

from pathlib import Path

from moca.config import ModelProfile, load_config
from moca.context import collect
from moca.provider import Done, FakeProvider, ProviderEvent, TextDelta, Usage
from moca.session import Session

PROFILE = ModelProfile(
    name="test",
    provider="openai-compatible",
    base_url="https://api.example.test/v1",
    model="fake-model",
)


def make_session(
    tmp_path: Path, scripts: list[list[ProviderEvent]]
) -> tuple[Session, FakeProvider]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "AGENTS.md").write_text("# agents rules\n")
    provider = FakeProvider(scripts=scripts)
    session = Session(profile=PROFILE, provider=provider, project_dir=project)
    return session, provider


def test_turn_streams_text_and_builds_history(tmp_path: Path) -> None:
    session, _ = make_session(
        tmp_path,
        scripts=[
            [
                TextDelta(text="Hello"),
                TextDelta(text="!"),
                Done(stop_reason="end_turn", usage=Usage(input_tokens=4, output_tokens=2)),
            ]
        ],
    )
    reply = session.turn("hi")
    assert reply == "Hello!"
    assert session.history == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello!"},
    ]


def test_request_carries_context_files_in_system_prompt(tmp_path: Path) -> None:
    session, provider = make_session(tmp_path, scripts=[[Done(stop_reason="end_turn")]])
    session.turn("hi")
    system = provider.requests[0].system
    assert "You are moca" in system
    assert "# agents rules" in system


def test_second_turn_includes_conversation_history(tmp_path: Path) -> None:
    session, provider = make_session(
        tmp_path,
        scripts=[
            [TextDelta(text="first reply"), Done(stop_reason="end_turn")],
            [TextDelta(text="second reply"), Done(stop_reason="end_turn")],
        ],
    )
    session.turn("one")
    session.turn("two")
    second_request = provider.requests[1]
    assert second_request.messages == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "first reply"},
        {"role": "user", "content": "two"},
    ]


def test_startup_banner_shows_active_profile_and_skills_count(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    session = Session(profile=PROFILE, provider=FakeProvider(), project_dir=project)
    banner = session.banner()
    assert "Active profile: test" in banner
    assert "skills: 0" in banner


def test_tool_call_events_reach_on_event(tmp_path: Path) -> None:
    from moca.provider import ToolCall

    session, _ = make_session(
        tmp_path,
        scripts=[
            [
                ToolCall(id="t1", name="read", arguments='{"path": "a.py"}'),
                Done(stop_reason="tool_calls"),
            ],
            [Done(stop_reason="end_turn")],
        ],
    )
    seen: list[str] = []
    reply = session.turn("read a.py", on_event=lambda ev: seen.append(type(ev).__name__))
    # ticket #4: the loop dispatches the read-only tool and reports its result.
    assert "StepStart" in seen
    assert "ToolStart" in seen
    assert "ToolResultEvent" in seen
    assert "StepEnd" in seen
    assert reply == ""  # no assistant text; the tool result feeds a further step


def test_config_loads_through_the_real_seam(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    (home / ".moca").mkdir(parents=True)
    (home / ".moca" / "config.yaml").write_text(
        "profiles:\n  real:\n    provider: openai-compatible\n"
        "    base_url: https://x.example/v1\n    model: m\n"
        "default_profile: real\n"
    )
    cfg = load_config(project, home=home)
    assert cfg.default_profile == "real"
    assert collect(project) == []  # no context files in empty project
