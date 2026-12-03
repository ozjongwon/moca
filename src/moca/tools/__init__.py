"""tools: the model-callable Tools — name, JSON-schema input, text result.

Each Tool is a deep module: the loop dispatches by name through the registry
(``dispatch``) and receives one text string, truncated with a clear marker
past the size cap. v1 set: read, write, edit, glob, grep, bash, ask_user,
skill — this slice ships the read-only trio.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_TRUNCATION_MARKER = "... [truncated: showing first {shown} of {total} characters]"


class ToolError(Exception):
    """A Tool was invoked incorrectly (unknown name, wrong dispatch)."""


@dataclass(frozen=True)
class ToolContext:
    """Carried into every Tool Call — what the tool needs about this turn."""

    project_dir: Path


@dataclass(frozen=True)
class Tool:
    """One Tool: name + description + JSON-schema input + run -> str.

    Per ARCHITECTURE.md, ``run(args, ctx) -> str`` returns plain text; errors
    are reported as error-text the model can read and adapt.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    run: Callable[[Mapping[str, Any], ToolContext], str]


def _truncate(output: str, max_chars: int) -> str:
    if max_chars <= 0 or len(output) <= max_chars:
        return output
    marker = _TRUNCATION_MARKER.format(shown=max_chars, total=len(output))
    return output[:max_chars] + "\n" + marker


class ToolRegistry:
    """The set of Tools the loop can dispatch to, by name."""

    def __init__(self, tools: Sequence[Tool], max_output_chars: int) -> None:
        self._tools = {t.name: t for t in tools}
        self._max_output_chars = max_output_chars

    def __iter__(self) -> Any:
        return iter(self._tools.values())

    def __len__(self) -> int:
        return len(self._tools)

    def __getitem__(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(name)
        return tool

    def specs(self) -> list[dict[str, Any]]:
        """Wire specs for the ProviderRequest: name, description, input_schema."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in self._tools.values()
        ]

    def dispatch(self, name: str, args: Mapping[str, Any], ctx: ToolContext) -> str:
        """Run one Tool Call by name; output is truncated past the size cap."""
        tool = self._tools.get(name)
        if tool is None:
            return _truncate(f"error: unknown tool '{name}'", self._max_output_chars)
        return _truncate(tool.run(args, ctx), self._max_output_chars)


def create_default_tools(project_dir: Path, tool_output_chars: int = 20_000) -> ToolRegistry:
    """The v1 read-only set — read, glob, grep — rooted at the project dir."""
    return ToolRegistry(
        tools=[
            _make_read(project_dir),
            _make_glob(project_dir),
            _make_grep(project_dir),
        ],
        max_output_chars=tool_output_chars,
    )


def _resolve(project_dir: Path, raw: object) -> Path:
    """Resolve a tool path argument against the project dir; no escaping."""
    candidate = (project_dir / str(raw or ".")).resolve()
    root = project_dir.resolve()
    if candidate != root and root not in candidate.parents:
        raise _ArgError(f"path escapes the project directory: {raw}")
    return candidate


class _ArgError(Exception):
    pass


def _arg(args: Mapping[str, Any], key: str, required: bool = True) -> str:
    value = args.get(key)
    if value is None:
        if required:
            raise _ArgError(f"missing required argument '{key}'")
        return ""
    return str(value)


def _safe_run(
    fn: Callable[[Mapping[str, Any], ToolContext], str],
) -> Callable[[Mapping[str, Any], ToolContext], str]:
    """Turn argument errors into error results the model can read and fix."""

    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        try:
            return fn(args, ctx)
        except _ArgError as exc:
            return f"error: {exc}"

    return run


def _make_read(project_dir: Path) -> Tool:
    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        path = _resolve(ctx.project_dir, _arg(args, "path"))
        if not path.is_file():
            return f"error: no such file: {_arg(args, 'path')}"
        return path.read_text(encoding="utf-8", errors="replace")

    return Tool(
        name="read",
        description=(
            "Read a text file's full content. Returns the file text; "
            "output is truncated past the size cap with a marker."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the project directory"}
            },
            "required": ["path"],
        },
        run=run,
    )


def _make_glob(project_dir: Path) -> Tool:
    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        pattern = _arg(args, "pattern")
        root = _resolve(ctx.project_dir, args.get("path", "."))
        if not root.is_dir():
            return f"error: no such directory: {args.get('path', '.')}"
        matches = sorted(
            p.relative_to(ctx.project_dir).as_posix() for p in root.glob(pattern) if p.is_file()
        )
        if not matches:
            return "no files matched"
        return "\n".join(matches)

    return Tool(
        name="glob",
        description="Find files by glob pattern (e.g. **/*.py) under an optional path.",
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Glob pattern"},
                "path": {"type": "string", "description": "Optional subdirectory to search under"},
            },
            "required": ["pattern"],
        },
        run=run,
    )


def _make_grep(project_dir: Path) -> Tool:
    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        pattern = _arg(args, "pattern")
        sub = _arg(args, "path", required=False)
        try:
            re.compile(pattern)
        except re.error as exc:
            return f"error: invalid regex: {exc}"
        root = _resolve(ctx.project_dir, sub if sub else ".")
        proc = subprocess.run(
            ["rg", "--line-number", "--no-heading", pattern, str(root)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 1:  # rg: no matches
            return "no matches"
        if proc.returncode != 0:
            return f"error: rg failed: {proc.stderr.strip()}"
        # Report paths relative to the project dir for stable, short output.
        rel = str(ctx.project_dir.resolve())
        lines = [
            line.replace(rel + "/", "", 1) if line.startswith(rel + "/") else line
            for line in proc.stdout.splitlines()
        ]
        return "\n".join(lines)

    return Tool(
        name="grep",
        description="Search file contents with a regex (ripgrep). Returns file:line: match lines.",
        input_schema={
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regular expression to search for"},
                "path": {
                    "type": "string",
                    "description": "Optional directory or file to scope the search",
                },
            },
            "required": ["pattern"],
        },
        run=run,
    )
