"""Sandbox seam: real bubblewrap, no LLM in the loop.

Tests assert externally observable behavior — the RunResult fields — never
internals of how bwrap is invoked.
"""

from pathlib import Path

import pytest

from moca.sandbox import RunResult, SandboxError, SandboxOpts, run


def sandbox_opts(project: Path, **kwargs: object) -> SandboxOpts:
    defaults = {
        "timeout_s": 10,
        "network": False,
        "output_cap": 20_000,
    }
    defaults.update(kwargs)  # type: ignore[arg-type]
    return SandboxOpts(project_dir=project, **defaults)  # type: ignore[arg-type]


class TestRun:
    def test_command_runs_and_returns_output(self, tmp_path: Path) -> None:
        result = run("echo hello-world", sandbox_opts(tmp_path))
        assert result.exit_code == 0
        assert "hello-world" in result.stdout
        assert result.stderr == ""
        assert result.truncated is False

    def test_stderr_is_captured_separately(self, tmp_path: Path) -> None:
        result = run("echo err-msg >&2", sandbox_opts(tmp_path))
        assert result.exit_code == 0
        assert result.stdout == ""
        assert "err-msg" in result.stderr

    def test_nonzero_exit_code_is_returned(self, tmp_path: Path) -> None:
        result = run("exit 3", sandbox_opts(tmp_path))
        assert result.exit_code == 3

    def test_project_dir_is_writable(self, tmp_path: Path) -> None:
        project = tmp_path / "project"
        project.mkdir()
        result = run(
            "echo inside > sandbox_file.txt && cat sandbox_file.txt",
            sandbox_opts(project),
        )
        assert result.exit_code == 0
        assert "inside" in result.stdout
        assert (project / "sandbox_file.txt").read_text() == "inside\n"

    def test_rest_of_filesystem_is_read_only(self, tmp_path: Path) -> None:
        result = run(
            "echo attempt > /etc/hostname.new 2>&1 || echo WRITE-FAILED",
            sandbox_opts(tmp_path),
        )
        assert "WRITE-FAILED" in result.stdout or result.exit_code != 0

    def test_network_is_off_by_default(self, tmp_path: Path) -> None:
        result = run(
            "(exec 3<>/dev/tcp/127.0.0.1/80) 2>/dev/null && echo NET-OPEN || echo NET-BLOCKED",
            sandbox_opts(tmp_path),
        )
        assert "NET-BLOCKED" in result.stdout

    def test_command_stays_inside_project(self, tmp_path: Path) -> None:
        result = run("pwd && ls", sandbox_opts(tmp_path))
        assert result.exit_code == 0
        assert str(tmp_path) in result.stdout

    def test_timeout_is_enforced(self, tmp_path: Path) -> None:
        result = run("sleep 30", sandbox_opts(tmp_path, timeout_s=1))
        assert result.exit_code == 124
        assert "timed out" in result.stderr.lower()

    def test_output_truncated_past_cap_with_marker(self, tmp_path: Path) -> None:
        result = run(
            "python -c 'print(\"x\"*50000)'",
            sandbox_opts(tmp_path, output_cap=100),
        )
        assert result.truncated is True
        assert "[truncated" in result.stdout
        assert len(result.stdout) < 200

    def test_missing_bubblewrap_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        empty = Path("/tmp/nonexistent-bin-for-moca")
        monkeypatch.setenv("PATH", str(empty))
        with pytest.raises(SandboxError):
            run("echo hi", sandbox_opts(Path("/tmp")))


def test_result_is_a_dataclass_with_expected_fields() -> None:
    result = RunResult(exit_code=0, stdout="o", stderr="e", truncated=True)
    assert (result.exit_code, result.stdout, result.stderr, result.truncated) == (
        0,
        "o",
        "e",
        True,
    )
