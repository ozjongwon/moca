"""Tools seam: read, glob, grep against a real tmp filesystem — no LLM involved.

Per the spec's testing decisions: the tool layer is an ordinary seam (filesystem
+ exec); tests assert externally observable behavior — the text result the model
would receive — never internals.
"""

from pathlib import Path
from typing import Any

import pytest

from moca.tools import ToolContext, create_default_tools


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def main():\n    return 1\n")
    (root / "src" / "util.py").write_text("value = 41\n")
    (root / "README.md").write_text("# project\n")
    return root


def ctx_for(project: Path) -> ToolContext:
    return ToolContext(project_dir=project)


def run(tool: Any, project: Path, args: dict[str, object]) -> str:
    return tool.run(args, ctx_for(project))


class TestRead:
    def test_read_returns_file_text(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        read = tools["read"]
        assert read is not None
        assert run(read, project, {"path": "src/app.py"}) == "def main():\n    return 1\n"

    def test_read_missing_file_reports_error(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        read = tools["read"]
        assert read is not None
        out = run(read, project, {"path": "nope.py"})
        assert out.startswith("error: ")
        assert "nope.py" in out

    def test_read_escapes_project_dir(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        read = tools["read"]
        assert read is not None
        out = run(read, project, {"path": "../outside.txt"})
        assert out.startswith("error: ")
        assert "outside" in out or "project" in out

    def test_read_output_truncated_past_size_cap(self, project: Path) -> None:
        big = project / "big.txt"
        big.write_text("x" * 50_000)
        registry = create_default_tools(project_dir=project, tool_output_chars=100)
        out = registry.dispatch("read", {"path": "big.txt"}, ctx_for(project))
        assert len(out) < 200
        assert "[truncated" in out


class TestGlob:
    def test_glob_finds_files_by_pattern(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        glob = tools["glob"]
        assert glob is not None
        out = run(glob, project, {"pattern": "**/*.py"})
        assert "src/app.py" in out
        assert "src/util.py" in out
        assert "README.md" not in out

    def test_glob_no_matches_says_so(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        glob = tools["glob"]
        assert glob is not None
        out = run(glob, project, {"pattern": "**/*.rs"})
        assert "no files matched" in out.lower()

    def test_glob_paths_relative_and_sorted(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        glob = tools["glob"]
        assert glob is not None
        out = run(glob, project, {"pattern": "**/*"})
        lines = [line for line in out.splitlines() if line]
        assert lines == sorted(lines)
        assert all(not line.startswith("/") for line in lines)


class TestGrep:
    def test_grep_finds_pattern_with_file_and_line(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        grep = tools["grep"]
        assert grep is not None
        out = run(grep, project, {"pattern": "def main"})
        assert "src/app.py" in out
        assert "def main" in out

    def test_grep_no_matches_says_so(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        grep = tools["grep"]
        assert grep is not None
        out = run(grep, project, {"pattern": "zzz_not_there"})
        assert "no matches" in out.lower()

    def test_grep_respects_path_scoping(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        grep = tools["grep"]
        assert grep is not None
        out = run(grep, project, {"pattern": "value", "path": "src"})
        assert "util.py" in out
        assert "README.md" not in out

    def test_grep_invalid_regex_is_an_error(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        grep = tools["grep"]
        assert grep is not None
        out = run(grep, project, {"pattern": "("})
        assert out.startswith("error: ")


class TestRegistry:
    def test_each_tool_has_name_description_schema(self, project: Path) -> None:
        for tool in create_default_tools(project_dir=project):
            assert tool.name
            assert tool.description
            assert tool.input_schema.get("type") == "object"

    def test_unknown_tool_name_returns_error_result(self, project: Path) -> None:
        registry = create_default_tools(project_dir=project)
        out = registry.dispatch("delete", {"path": "x"}, ctx_for(project))
        assert out.startswith("error: ")
        assert "unknown tool" in out

    def test_dispatch_returns_plain_text(self, project: Path) -> None:
        registry = create_default_tools(project_dir=project)
        out = registry.dispatch("read", {"path": "src/util.py"}, ctx_for(project))
        assert out == "value = 41\n"


class TestWrite:
    def test_write_creates_file_and_returns_diff(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        write = tools["write"]
        out = run(write, project, {"path": "new.txt", "content": "hello\n"})
        assert "new file" in out or "new file mode" in out or "+hello" in out
        assert (project / "new.txt").read_text() == "hello\n"

    def test_write_overwrites_and_returns_diff(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        write = tools["write"]
        out = run(write, project, {"path": "src/app.py", "content": "def main():\n    return 2\n"})
        assert "-    return 1" in out
        assert "+    return 2" in out
        assert (project / "src" / "app.py").read_text() == "def main():\n    return 2\n"

    def test_write_preview_does_not_modify(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        write = tools["write"]
        assert write.preview is not None
        preview = write.preview({"path": "new.txt", "content": "preview\n"}, ctx_for(project))
        assert "+preview" in preview
        assert not (project / "new.txt").exists()

    def test_write_path_escapes_project_dir(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        write = tools["write"]
        out = run(write, project, {"path": "../outside.txt", "content": "x"})
        assert out.startswith("error: ")

    def test_write_path_is_directory(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        write = tools["write"]
        out = run(write, project, {"path": "src", "content": "x"})
        assert out.startswith("error: ")


class TestEdit:
    def test_edit_replaces_and_returns_diff(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        edit = tools["edit"]
        out = run(
            edit,
            project,
            {"path": "src/util.py", "old_string": "41", "new_string": "42"},
        )
        assert "-value = 41" in out
        assert "+value = 42" in out
        assert (project / "src" / "util.py").read_text() == "value = 42\n"

    def test_edit_preview_does_not_modify(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        edit = tools["edit"]
        assert edit.preview is not None
        preview = edit.preview(
            {"path": "src/util.py", "old_string": "41", "new_string": "42"}, ctx_for(project)
        )
        assert "+value = 42" in preview
        assert (project / "src" / "util.py").read_text() == "value = 41\n"

    def test_edit_old_string_not_found_is_error(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        edit = tools["edit"]
        out = run(
            edit,
            project,
            {"path": "src/util.py", "old_string": "nope", "new_string": "x"},
        )
        assert out.startswith("error: ")
        assert "not found" in out

    def test_edit_old_string_matches_multiple_is_error(self, project: Path) -> None:
        (project / "src" / "dup.py").write_text("a a a\n")
        tools = create_default_tools(project_dir=project)
        edit = tools["edit"]
        out = run(
            edit,
            project,
            {"path": "src/dup.py", "old_string": "a", "new_string": "b"},
        )
        assert out.startswith("error: ")
        assert "matches" in out

    def test_edit_missing_file_is_error(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        edit = tools["edit"]
        out = run(
            edit,
            project,
            {"path": "src/nope.py", "old_string": "a", "new_string": "b"},
        )
        assert out.startswith("error: ")
        assert "no such file" in out


class TestBash:
    def test_bash_runs_command_inside_sandbox(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        out = run(bash, project, {"command": "echo hello-bash"})
        assert "exit_code: 0" in out
        assert "hello-bash" in out

    def test_bash_writes_inside_project(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        out = run(bash, project, {"command": "echo inside > bfile.txt && cat bfile.txt"})
        assert "exit_code: 0" in out
        assert "inside" in out
        assert (project / "bfile.txt").read_text() == "inside\n"

    def test_bash_confined_to_project_dir(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        out = run(
            bash,
            project,
            {"command": "echo attempt > /etc/hostname.new 2>&1 || echo WRITE-FAILED"},
        )
        assert "WRITE-FAILED" in out or out.startswith("error: ")

    def test_bash_network_blocked(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        out = run(
            bash,
            project,
            {
                "command": (
                    "(exec 3<>/dev/tcp/127.0.0.1/80) 2>/dev/null "
                    "&& echo NET-OPEN || echo NET-BLOCKED"
                )
            },
        )
        assert "NET-BLOCKED" in out

    def test_bash_returns_stderr_and_exit_code(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        out = run(bash, project, {"command": "echo err-msg >&2; exit 4"})
        assert "exit_code: 4" in out
        assert "err-msg" in out

    def test_bash_output_truncated_past_cap(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project, tool_output_chars=100)
        bash = tools["bash"]
        out = run(bash, project, {"command": "python -c 'print(\"x\"*50000)' || true"})
        assert "[truncated" in out
        assert len(out) < 300

    def test_bash_timeout_enforced(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project, bash_timeout_s=1)
        bash = tools["bash"]
        out = run(bash, project, {"command": "sleep 30"})
        assert "exit_code: 124" in out
        assert "timed out" in out.lower()

    def test_bash_preview_shows_command(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        assert bash.preview is not None
        preview = bash.preview({"command": "echo hello"}, ctx_for(project))
        assert preview == "$ echo hello"

    def test_bash_preview_missing_command_is_error(self, project: Path) -> None:
        tools = create_default_tools(project_dir=project)
        bash = tools["bash"]
        assert bash.preview is not None
        out = bash.preview({}, ctx_for(project))
        assert out.startswith("error: ")
