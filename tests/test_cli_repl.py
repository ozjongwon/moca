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


def test_repl_survives_provider_auth_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  dev:\n    provider: fake\ndefault_profile: dev\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    # A provider that auth-fails on the first call.
    from moca.provider import AuthError, FakeProvider

    provider = FakeProvider(errors=[AuthError("HTTP 401")])

    import moca.cli as cli_mod

    original = cli_mod.build_provider
    cli_mod.build_provider = lambda profile: (provider, [])  # type: ignore[assignment]
    try:
        result = CliRunner().invoke(app, [], input="hello\n/quit\n")
    finally:
        cli_mod.build_provider = original

    assert result.exit_code == 0, result.output
    assert "provider error" in result.output
    assert "AuthError" not in result.output  # no traceback leaked
    # and the REPL is still alive: /quit exits cleanly afterwards
    assert "Active profile: dev" in result.output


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


def test_one_shot_aborts_nonzero_on_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  dev:\n    provider: fake\n"
        "    model: fake-model\n"
        "default_profile: dev\n"
        "safety:\n  allow: [read, glob, grep]\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    # A provider that asks for a write (Safety Policy defaults write→ask),
    # which one-shot must auto-reject and exit non-zero.
    from moca.provider import Done, FakeProvider, ToolCall

    provider = FakeProvider(
        scripts=[
            [
                ToolCall(
                    id="t1",
                    name="write",
                    arguments='{"path": "new.txt", "content": "hello"}',
                )
            ],
            [Done(stop_reason="end_turn")],
        ]
    )

    import moca.cli as cli_mod

    original = cli_mod.build_provider
    cli_mod.build_provider = lambda profile: (provider, [])  # type: ignore[assignment]
    try:
        result = CliRunner().invoke(app, ["--one-shot"], input="anything\n")
    finally:
        cli_mod.build_provider = original

    assert result.exit_code == 1, result.output
    assert "one-shot: auto-rejecting" in result.output


def test_repl_model_switch_between_profiles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UC7: /model <profile> switches the Active Profile from the REPL."""
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n"
        "  fast:\n    provider: fake\n"
        "  careful:\n    provider: fake\n"
        "default_profile: fast\n"
        "fallback_chain: [fast, careful]\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    result = CliRunner().invoke(app, [], input="/model careful\n/quit\n")

    assert result.exit_code == 0, result.output
    assert "Active profile: fast" in result.output  # started on fast
    # The confirmation is printed exactly once (not double-rendered).
    assert result.output.count("switched to profile 'careful'") == 1


def test_repl_model_switch_unknown_profile_lists_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UC7: an unknown profile name lists the available ones and does not crash."""
    home = tmp_path / "home"
    (home / ".moca").mkdir(parents=True)
    project = tmp_path / "project"
    (project / ".moca").mkdir(parents=True)
    (project / ".moca" / "config.yaml").write_text(
        "profiles:\n  fast:\n    provider: fake\n  careful:\n    provider: fake\n"
        "default_profile: fast\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)

    result = CliRunner().invoke(app, [], input="/model ghost\n/quit\n")

    assert result.exit_code == 0, result.output
    assert "unknown profile 'ghost'" in result.output
    assert "careful, fast" in result.output
