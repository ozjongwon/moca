"""tools: the model-callable Tools — name, JSON-schema input, text result.

Each Tool is a deep module: the loop dispatches by name through the registry
(``dispatch``) and receives one text string, truncated with a clear marker
past the size cap. v1 set: read, write, edit, glob, grep, bash, ask_user,
skill — this slice ships the read-only trio.
"""

from __future__ import annotations

import difflib
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from moca.sandbox import TRUNCATION_MARKER, SandboxOpts
from moca.sandbox import run as sandbox_run
from moca.skills import Skill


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

    Tools that modify files (write, edit) may also expose ``preview``,
    which returns the diff the change would produce *without* applying it.
    The loop uses this to show the user a diff for Approval before anything
    is written.
    """

    name: str
    description: str
    input_schema: dict[str, Any]
    run: Callable[[Mapping[str, Any], ToolContext], str]
    preview: Callable[[Mapping[str, Any], ToolContext], str] | None = None


def _truncate(output: str, max_chars: int) -> str:
    if max_chars <= 0 or len(output) <= max_chars:
        return output
    marker = TRUNCATION_MARKER.format(shown=max_chars, total=len(output))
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


def create_default_tools(
    project_dir: Path,
    tool_output_chars: int = 20_000,
    bash_timeout_s: int = 120,
    skills: dict[str, Skill] | None = None,
) -> ToolRegistry:
    """The v1 tool set — read, glob, grep plus write, edit and bash — rooted at the project dir.

    write and edit need Approval before anything is written. The tools
    themselves never prompt; they return a unified diff so the loop/cli can
    render it and the user can approve or reject.

    bash runs inside the bubblewrap sandbox (project writable, rest read-only,
    network off by default), honoring the timeout and output cap.

    The ``skill`` Tool performs a Skill Load by name (UC6): the model can load
    a Skill's body into context on demand through this generic Tool.
    """
    tools: list[Tool] = [
        _make_read(project_dir),
        _make_write(project_dir),
        _make_edit(project_dir),
        _make_glob(project_dir),
        _make_grep(project_dir),
        _make_bash(timeout_s=bash_timeout_s, output_cap=tool_output_chars),
    ]
    if skills is not None:
        tools.append(_make_skill(skills))
    return ToolRegistry(tools, max_output_chars=tool_output_chars)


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


def _make_write(project_dir: Path) -> Tool:
    """Create a new file or overwrite an existing one.

    ``preview`` returns the unified diff the write would produce without
    touching the filesystem; ``run`` applies the write and returns the same
    diff. Nothing is written until the loop dispatches ``run`` after an
    allow/ask decision; the tool itself never prompts.
    """

    def preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
        loaded = _resolve_and_read(ctx, args, require_file=False)
        if isinstance(loaded, str):
            return loaded
        path_str, _path, current = loaded
        content = _arg(args, "content", required=False)
        return _unified_diff(path_str, current, content)

    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        loaded = _resolve_and_read(ctx, args, require_file=False)
        if isinstance(loaded, str):
            return loaded
        path_str, path, current = loaded
        content = _arg(args, "content", required=False)
        diff = _unified_diff(path_str, current, content)
        path.write_text(content, encoding="utf-8")
        return diff

    return Tool(
        name="write",
        description=(
            "Write (create or overwrite) a text file at a path relative to "
            "the project directory. Returns a unified diff; the harness "
            "prompts for Approval before the write takes effect unless the "
            "Safety Policy allows it outright."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the project directory",
                },
                "content": {
                    "type": "string",
                    "description": "Full file content to write",
                },
            },
            "required": ["path", "content"],
        },
        run=run,
        preview=preview,
    )


def _make_edit(project_dir: Path) -> Tool:
    """Apply a string-based edit to an existing file.

    ``preview`` returns the unified diff without modifying the file;
    ``run`` applies the edit. old_string must match exactly once; otherwise
    the edit is rejected with an error result the model can adapt from.
    """

    def preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
        loaded = _resolve_and_read(ctx, args, require_file=True)
        if isinstance(loaded, str):
            return loaded
        path_str, _path, current = loaded
        old_string = _arg(args, "old_string")
        new_string = _arg(args, "new_string", required=False)
        return _edit_diff(path_str, current, old_string, new_string)

    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        loaded = _resolve_and_read(ctx, args, require_file=True)
        if isinstance(loaded, str):
            return loaded
        path_str, path, current = loaded
        old_string = _arg(args, "old_string")
        new_string = _arg(args, "new_string", required=False)
        diff = _edit_diff(path_str, current, old_string, new_string)
        if not diff.startswith("error: "):
            updated = current.replace(old_string, new_string, 1)
            path.write_text(updated, encoding="utf-8")
        return diff

    return Tool(
        name="edit",
        description=(
            "Replace old_string with new_string in an existing file at a path "
            "relative to the project directory. old_string must match exactly "
            "once. Returns a unified diff; the harness prompts for Approval "
            "before the edit takes effect unless the Safety Policy allows it "
            "outright."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path relative to the project directory",
                },
                "old_string": {
                    "type": "string",
                    "description": "Text to find and replace (must match exactly once)",
                },
                "new_string": {
                    "type": "string",
                    "description": "Text to replace old_string with",
                },
            },
            "required": ["path", "old_string", "new_string"],
        },
        run=run,
        preview=preview,
    )


def _resolve_and_read(
    ctx: ToolContext, args: Mapping[str, Any], require_file: bool
) -> str | tuple[str, Path, str]:
    """Resolve a path, validate it, and return (path_str, path, current_text).

    Returns an error string when the path is invalid for editing. When
    ``require_file`` is True the path must be an existing file; otherwise a
    nonexistent file is treated as empty (create).
    """
    path_str = _arg(args, "path")
    path = _resolve(ctx.project_dir, path_str)
    if require_file and not path.is_file():
        return f"error: no such file: {path_str}"
    if path.is_dir():
        return f"error: path is a directory: {path_str}"
    current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    return path_str, path, current


def _edit_diff(path_str: str, current: str, old_string: str, new_string: str) -> str:
    """Validate old_string and return the unified diff of the edit."""

    count = current.count(old_string)
    if count == 0:
        return f"error: old_string not found in {path_str}"
    if count > 1:
        return f"error: old_string matches {count} times in {path_str}; make it more specific"
    updated = current.replace(old_string, new_string, 1)
    return _unified_diff(path_str, current, updated)


def _unified_diff(path: str, current: str, updated: str) -> str:
    """Build a unified diff between current and updated file content.

    New files (no current content) use ``/dev/null`` as the ``a/`` side, so
    the diff header is a standard create-file diff.
    """
    from_current = current.splitlines(keepends=True)
    to_updated = updated.splitlines(keepends=True)
    fromfile = f"a/{path}" if current else "/dev/null"
    diff = difflib.unified_diff(
        from_current,
        to_updated,
        fromfile=fromfile,
        tofile=f"b/{path}",
        lineterm="",
    )
    lines = list(diff)
    if not lines:
        return "(no changes)"
    return "".join(lines)


def _make_bash(
    *,
    timeout_s: int = 120,
    output_cap: int = 20_000,
) -> Tool:
    """Run a shell command inside the bubblewrap sandbox.

    Returns ``exit_code``, ``stdout`` and ``stderr`` as text plus a
    truncated flag, all flattened into a single text result for the model.
    """

    def preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
        try:
            command = _arg(args, "command")
        except _ArgError as exc:
            return f"error: {exc}"
        return f"$ {command}"

    @_safe_run
    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        command = _arg(args, "command")
        result = sandbox_run(
            command,
            SandboxOpts(
                project_dir=ctx.project_dir,
                timeout_s=timeout_s,
                network=False,
                output_cap=output_cap,
            ),
        )
        lines = [
            f"exit_code: {result.exit_code}",
            "--- stdout ---",
            result.stdout,
            "--- stderr ---",
            result.stderr,
        ]
        return "\n".join(lines)

    return Tool(
        name="bash",
        description=(
            "Run a shell command inside the bubblewrap sandbox. The project "
            "directory is writable; the rest of the filesystem is read-only; "
            "network is off. Returns exit_code, stdout and stderr. Output is "
            "truncated past the size cap with a marker. Requires Approval "
            "before running."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Shell command to run inside the sandbox",
                }
            },
            "required": ["command"],
        },
        run=run,
        preview=preview,
    )


def _make_skill(skills: dict[str, Skill]) -> Tool:
    """The ``skill`` Tool: perform a Skill Load by name (UC6).

    Returns the Skill's body as text so the model can read it on demand and
    records a ``skill_load`` event in the session transcript (UC6:
    "Loaded Skills are noted in the Transcript").
    """

    def run(args: Mapping[str, Any], ctx: ToolContext) -> str:
        name = str(args.get("name", "")).strip()
        if not name:
            return "error: missing required argument 'name'"
        try:
            skill = skills[name]
        except KeyError:
            import difflib

            suggestions = difflib.get_close_matches(name, list(skills.keys()), n=4, cutoff=0.3)
            hint = f"\n  Did you mean: {', '.join(suggestions)}?" if suggestions else ""
            return f"error: unknown skill '{name}'{hint}"
        if skill.disable_model_invocation:
            return (
                f"error: skill '{name}' is not available to the model "
                f"(disable-model-invocation is set). Invoke it with /{name} instead."
            )
        from moca import transcript

        transcript.append(
            transcript.Event(
                type=transcript.SKILL_LOAD,
                data={"skill": name, "arguments": ""},
            ),
            ctx.project_dir,
        )
        return f"# Skill: {skill.name}\n\n{skill.description}\n\n---\n\n{skill.body}"

    return Tool(
        name="skill",
        description=(
            "Load a Skill's body into context by name. Takes a single "
            "``name`` argument (the skill to load) and returns its full "
            "instruction body so the model can follow it on this turn. Only "
            "each skill's name and description are visible until it is "
            "loaded (Progressive Disclosure)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name of the skill to load (e.g. tdd, grilling)",
                }
            },
            "required": ["name"],
        },
        run=run,
    )
