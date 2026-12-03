"""CLI REPL end-to-end: banner, streamed reply, /quit — via CliRunner."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from moca.cli import app


def test_repl_smoke_with_fake_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  dev:\n    provider: fake\ndefault_profile: dev\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    result = CliRunner().invoke(app, [], input="hello\n/quit\n")

    assert result.exit_code == 0
    assert "Active profile: dev" in result.output
    assert "moca>" in result.output  # the turn streamed a reply


def test_repl_reports_config_error_and_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    (home / ".moca" / "config.yaml").write_text("profiles: [broken\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, [], input="\n")

    assert result.exit_code == 1
    assert "config error" in result.output


def test_repl_without_any_profiles_exits_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, [], input="\n")

    assert result.exit_code == 1
    assert "No Model Profiles configured" in result.output
