"""CLI --resume (ticket #5): replay latest transcript and continue."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from moca import transcript as tr
from moca.cli import app
from moca.config import ModelProfile
from moca.provider import Done, FakeProvider, TextDelta
from moca.session import Session


def _make_fake_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  dev:\n    provider: fake\ndefault_profile: dev\n"
    )
    return project


def test_resume_flag_runs_repl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = _make_fake_project(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    result = CliRunner().invoke(app, ["--resume"], input="hello\n/quit\n")

    assert result.exit_code == 0
    assert "Active profile: dev" in result.output
    assert "moca>" in result.output


def test_resume_replays_transcript_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = _make_fake_project(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    profile = ModelProfile(name="dev", provider="fake", base_url="", model="")

    # Seed a transcript: user said "one", assistant said "first reply".
    session = Session(
        profile=profile,
        provider=FakeProvider(
            scripts=[[TextDelta(text="first reply"), Done(stop_reason="end_turn")]]
        ),
        project_dir=project,
    )
    session.turn("one")

    messages, _ = tr.replay(tr.session_path(project))
    assert messages == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "first reply"},
    ]

    # Resume just quits; no crash, banner shows restored profile.
    result = CliRunner().invoke(app, ["--resume"], input="/quit\n")
    assert result.exit_code == 0
    assert "Active profile: dev" in result.output


def test_resume_profile_flag_overrides_restored_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = _make_fake_project(tmp_path)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  dev:\n    provider: fake\n  other:\n    provider: fake\n"
        "default_profile: dev\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    profile = ModelProfile(name="dev", provider="fake", base_url="", model="")
    session = Session(
        profile=profile,
        provider=FakeProvider(
            scripts=[[TextDelta(text="first reply"), Done(stop_reason="end_turn")]]
        ),
        project_dir=project,
    )
    session.turn("one")

    # Resume with --profile other should use 'other', overriding restored 'dev'.
    result = CliRunner().invoke(app, ["--resume", "--profile", "other"], input="/quit\n")
    assert result.exit_code == 0
    assert "Active profile: other" in result.output
