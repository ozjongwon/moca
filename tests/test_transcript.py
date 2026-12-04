"""Transcript (ticket #5): append-only JSONL sessions under ~/.moca/sessions,
replay for --resume, and per-step token usage recorded on assistant events.
"""

import json
from pathlib import Path

from moca import transcript
from moca.config import ModelProfile
from moca.provider import Done, FakeProvider, ProviderEvent, TextDelta, Usage
from moca.session import Session

PROFILE = ModelProfile(
    name="test",
    provider="openai-compatible",
    base_url="https://api.example.test/v1",
    model="fake-model",
)


def make_session(
    tmp_path: Path,
    scripts: list[list[ProviderEvent]],
    history: list[dict[str, str]] | None = None,
) -> tuple[Session, FakeProvider, Path]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "AGENTS.md").write_text("# agents rules\n")
    provider = FakeProvider(scripts=scripts)
    session = Session(
        profile=PROFILE,
        provider=provider,
        project_dir=project,
        history=history,
    )
    return session, provider, project


def test_transcript_append_and_replay_roundtrip(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    path = transcript.session_path(project)

    transcript.append(
        transcript.Event(
            type=transcript.USER,
            step=1,
            data={"content": "hello"},
        ),
        project_dir=project,
    )
    transcript.append(
        transcript.Event(
            type=transcript.ASSISTANT,
            step=1,
            data={"content": "hi!", "usage": [{"input_tokens": 1, "output_tokens": 2}]},
        ),
        project_dir=project,
    )

    messages, state = transcript.replay(path)
    assert messages == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi!"},
    ]
    assert state["active_profile"] is None
    assert state["model_switches"] == []


def test_append_is_append_only_and_line_delimited(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    path = transcript.session_path(project)

    transcript.append(
        transcript.Event(type=transcript.USER, data={"content": "a"}), project_dir=project
    )
    transcript.append(
        transcript.Event(type=transcript.USER, data={"content": "b"}), project_dir=project
    )

    raw = path.read_text(encoding="utf-8")
    lines = [line for line in raw.splitlines() if line.strip()]
    assert len(lines) == 2
    first, second = [json.loads(line) for line in lines]
    assert first["type"] == "user" and first["data"]["content"] == "a"
    assert second["type"] == "user" and second["data"]["content"] == "b"


def test_replay_missing_file_is_fresh_not_error(tmp_path: Path) -> None:
    missing = tmp_path / "nope" / "sessions" / "missing.jsonl"
    messages, state = transcript.replay(missing)
    assert messages == []
    assert state["active_profile"] is None


def test_replay_empty_file_is_fresh_not_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    messages, _ = transcript.replay(empty)
    assert messages == []


def test_session_turn_appends_transcript_events(tmp_path: Path) -> None:
    session, _provider, project = make_session(
        tmp_path,
        scripts=[
            [TextDelta(text="hi!"), Done(stop_reason="end_turn")],
        ],
    )
    session.turn("hello")

    path = transcript.session_path(project)
    raw = path.read_text(encoding="utf-8")
    lines = [json.loads(line) for line in raw.splitlines() if line.strip()]
    types = [event["type"] for event in lines]
    assert types == ["model_switch", "user", "assistant"]
    assert lines[0]["data"]["profile"] == "test"
    assert lines[1]["data"]["content"] == "hello"
    assert lines[2]["data"]["content"] == "hi!"
    assert lines[2]["step"] == 1
    assert lines[2]["data"]["usage"] == [{"step": 1, "input_tokens": 0, "output_tokens": 0}]


def test_session_turn_records_tool_call_and_result(tmp_path: Path) -> None:
    session, _provider, project = make_session(
        tmp_path,
        scripts=[
            [
                TextDelta(text="reading..."),
                __import__("moca.provider", fromlist=["ToolCall"]).ToolCall(
                    id="t1", name="read", arguments='{"path": "a.py"}'
                ),
                Done(stop_reason="tool_calls"),
            ],
            [TextDelta(text="done"), Done(stop_reason="end_turn")],
        ],
    )
    session.turn("read a.py")

    path = transcript.session_path(project)
    events = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    types = [event["type"] for event in events]
    assert types == ["model_switch", "user", "tool_call", "tool_result", "assistant"]
    assert events[0]["data"]["profile"] == "test"
    assert events[2]["data"]["name"] == "read"
    assert events[3]["data"]["name"] == "read"
    assert events[3]["data"]["result"] == "error: no such file: a.py"


def test_session_resume_restores_active_profile(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)

    provider = FakeProvider(
        scripts=[
            [TextDelta(text="first reply"), Done(stop_reason="end_turn")],
        ]
    )
    session1 = Session(profile=PROFILE, provider=provider, project_dir=project)
    session1.turn("one")

    messages, state = transcript.replay(transcript.session_path(project))
    assert state["active_profile"] == "test"
    assert state["model_switches"] == [{"profile": "test"}]
    assert messages == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "first reply"},
    ]


def test_session_resume_derives_history_from_transcript(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)

    # First session writes a transcript.
    provider = FakeProvider(
        scripts=[
            [TextDelta(text="first reply"), Done(stop_reason="end_turn")],
        ]
    )
    session1 = Session(profile=PROFILE, provider=provider, project_dir=project)
    session1.turn("one")

    # Second session replays that transcript as history (--resume).
    messages, _ = transcript.replay(transcript.session_path(project))
    provider2 = FakeProvider(
        scripts=[
            [TextDelta(text="second reply"), Done(stop_reason="end_turn")],
        ]
    )
    session2 = Session(profile=PROFILE, provider=provider2, project_dir=project, history=messages)
    session2.turn("two")

    second_request = provider2.requests[0]
    roles = [m["role"] for m in second_request.messages]
    assert roles == ["user", "assistant", "user"]
    assert second_request.messages == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "first reply"},
        {"role": "user", "content": "two"},
    ]


def test_transcript_records_per_step_token_usage(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    provider = FakeProvider(
        scripts=[
            [
                TextDelta(text="a"),
                Done(stop_reason="end_turn", usage=Usage(input_tokens=3, output_tokens=4)),
            ],
            [
                TextDelta(text="b"),
                Done(stop_reason="end_turn", usage=Usage(input_tokens=5, output_tokens=6)),
            ],
        ]
    )
    session = Session(profile=PROFILE, provider=provider, project_dir=project)
    session.turn("one")
    session.turn("two")

    events = [
        json.loads(line)
        for line in transcript.session_path(project).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assistant_events = [e for e in events if e["type"] == "assistant"]
    assert assistant_events[0]["data"]["usage"] == [
        {"step": 1, "input_tokens": 3, "output_tokens": 4}
    ]
    assert assistant_events[1]["data"]["usage"] == [
        {"step": 1, "input_tokens": 5, "output_tokens": 6}
    ]


def test_replay_derives_context_used_from_last_step_input_tokens(tmp_path: Path) -> None:
    """Transcript is truth: replay recovers the context size for the /model warning."""
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    provider = FakeProvider(
        scripts=[
            [TextDelta(text="a"), Done(stop_reason="end_turn", usage=Usage(3, 4))],
            [TextDelta(text="b"), Done(stop_reason="end_turn", usage=Usage(11, 6))],
        ]
    )
    session = Session(profile=PROFILE, provider=provider, project_dir=project)
    session.turn("one")
    session.turn("two")

    _, state = transcript.replay(transcript.session_path(project))
    # The last assistant event's input_tokens (not a cumulative sum).
    assert state["context_used"] == 11
