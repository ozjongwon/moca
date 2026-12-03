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
        out = registry.dispatch("write", {"path": "x", "content": "y"}, ctx_for(project))
        assert out.startswith("error: ")
        assert "unknown tool" in out

    def test_dispatch_returns_plain_text(self, project: Path) -> None:
        registry = create_default_tools(project_dir=project)
        out = registry.dispatch("read", {"path": "src/util.py"}, ctx_for(project))
        assert out == "value = 41\n"
