"""skills: discovery, describe, load and invoke Skills (data, not code).

A Skill is a folder containing a ``SKILL.md`` (YAML frontmatter + body) and
optional reference files. The harness never hard-codes a specific Skill's
behaviour — it only discovers, describes, loads and invokes them generically.

Public interface: ``build_registry(dirs)``, ``describe(registry)``,
``load(registry, name)``, ``invoke(registry, name, args)``, and
``close_matches(name, registry)`` for helpful unknown-skill errors.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


@dataclass(frozen=True)
class Skill:
    """One discovered Skill: frontmatter metadata plus the SKILL.md body."""

    name: str
    description: str
    disable_model_invocation: bool
    argument_hint: str | None
    path: Path  # the SKILL.md file
    body: str  # the SKILL.md body (frontmatter stripped)


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a SKILL.md into (frontmatter dict, body). No frontmatter -> ({}, text)."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    raw = match.group(1)
    try:
        loaded = yaml.safe_load(raw)
    except yaml.YAMLError:
        loaded = None
    data: dict[str, Any] = cast(dict[str, Any], loaded) if isinstance(loaded, dict) else {}
    body = text[match.end() :]
    return data, body


def _skill_from_file(path: Path) -> Skill | None:
    """Parse one SKILL.md into a Skill, or return None if it has no name."""
    text = path.read_text(encoding="utf-8")
    frontmatter, body = _parse_frontmatter(text)
    name = str(frontmatter.get("name", "")).strip() or path.parent.name
    description = str(frontmatter.get("description", "")).strip()
    disable_model_invocation = bool(frontmatter.get("disable-model-invocation", False))
    argument_hint = frontmatter.get("argument-hint")
    argument_hint = str(argument_hint) if argument_hint is not None else None
    return Skill(
        name=name,
        description=description,
        disable_model_invocation=disable_model_invocation,
        argument_hint=argument_hint,
        path=path,
        body=body,
    )


def build_registry(dirs: list[str]) -> dict[str, Skill]:
    """Scan the configured skill directories for ``*/SKILL.md`` files.

    ``dirs`` is searched in order; the **first** directory to define a skill
    name wins on a name clash (so with the default ``skills.dirs`` of
    ``[user, project, vendored]`` the vendored tree is the fallback default).
    Home-dir prefixes (``~``) and project-relative paths are resolved.

    Returns a dict keyed by skill name.
    """
    registry: dict[str, Skill] = {}
    for raw_dir in dirs:
        skill_dir = Path(raw_dir).expanduser()
        if not skill_dir.is_dir():
            continue
        for skill_md in sorted(skill_dir.glob("**/SKILL.md")):
            skill = _skill_from_file(skill_md)
            if skill is None or not skill.name:
                continue
            if skill.name in registry:
                # First directory wins on name clash (see module docstring).
                continue
            registry[skill.name] = skill
    return registry


def describe(registry: dict[str, Skill]) -> str:
    """Render names + descriptions for the system prompt (Progressive Disclosure).

    Only model-invocable skills (those without ``disable-model-invocation``)
    appear in the menu — user-invoked skills stay reachable via ``/name`` but
    are hidden from the model's autonomous discovery. Bodies are loaded on
    demand via ``load`` / ``invoke``.
    """
    if not registry:
        return ""
    lines = ["Available Skills (invoke with /<name> [args]):"]
    for name in sorted(registry):
        skill = registry[name]
        if skill.disable_model_invocation:
            continue
        hint = f" — {skill.argument_hint}" if skill.argument_hint else ""
        lines.append(f"  /{name}{hint}: {skill.description}")
    if len(lines) == 1:
        # Only the header — no model-invocable skills to show.
        return ""
    return "\n".join(lines)


def load(registry: dict[str, Skill], name: str) -> Skill:
    """Return the Skill by name, raising KeyError with close matches if unknown."""
    if name in registry:
        return registry[name]
    suggestions = close_matches(name, registry)
    hint = ""
    if suggestions:
        hint = f"\n  Did you mean: {', '.join(suggestions)}?"
    raise KeyError(f"unknown skill '{name}'{hint}")


def invoke(registry: dict[str, Skill], name: str, args: str) -> str:
    """Perform a Skill Load for ``/name args``: body + args as the user turn.

    Returns the user-turn text that the session appends to the transcript and
    feeds back into the model. Unknown names raise KeyError (see ``load``).
    """
    skill = load(registry, name)
    parts: list[str] = []
    parts.append(f"# Skill: {skill.name}")
    if skill.description:
        parts.append(f"\n{skill.description}")
    parts.append(f"\n\n---\n\n{skill.body}")
    if args.strip():
        parts.append(f"\n\n---\n\nArguments: {args}")
    return "".join(parts)


def close_matches(name: str, registry: dict[str, Skill]) -> list[str]:
    """Return up to 4 close-matching skill names for an unknown ``name``."""
    import difflib

    return difflib.get_close_matches(name, list(registry.keys()), n=4, cutoff=0.3)
