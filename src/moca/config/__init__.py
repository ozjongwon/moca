"""config: load_config(cwd) — user-level then project-level config.yaml, project wins.

Reads API keys only from environment variables named by ``api_key_env``; the
user-level ``~/.moca/.env`` seeds those variables without ever overriding the
real environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import yaml

from moca.safety import DEFAULT_ALLOWED_TOOLS, DEFAULT_DENY_COMMANDS, SafetyPolicy


class ConfigError(Exception):
    """Config files are malformed or internally inconsistent."""


@dataclass(frozen=True)
class ModelProfile:
    """A named Model Profile: provider adapter + model id + where its key lives."""

    name: str
    provider: str
    base_url: str | None = None
    model: str | None = None
    api_key_env: str | None = None
    parameters: dict[str, object] = field(default_factory=dict[str, object])
    # Context window (in tokens) for the context-budget guardrail; None means
    # the guardrail cannot warn on this profile's window.
    context_window: int | None = None


@dataclass(frozen=True)
class Limits:
    """Guardrail configuration (CONTEXT.md: configured under ``limits``)."""

    max_steps: int = 100
    tool_output_chars: int = 20_000
    # Failure-loop guardrail: warn after this many consecutive tool failures,
    # hard-stop after this many.
    failure_warn: int = 3
    failure_stop: int = 6
    # Context-budget guardrail: warn when usage crosses this pct of the
    # Active Profile's context window; stop when exceeded.
    context_warn_pct: int = 80


DEFAULT_SKILLS_DIRS: list[str] = [
    ".moca/skills",
    "~/.moca/skills",
    "skills/",
]


@dataclass(frozen=True)
class Config:
    profiles: dict[str, ModelProfile]
    default_profile: str | None
    fallback_chain: list[str]
    limits: Limits = field(default_factory=Limits)
    safety: SafetyPolicy = field(default_factory=SafetyPolicy)
    skills_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_SKILLS_DIRS))


def resolve_api_key(profile: ModelProfile) -> str | None:
    """The API key for a profile, from the env var its ``api_key_env`` names."""
    if profile.api_key_env is None:
        return None
    return os.environ.get(profile.api_key_env)


def load_config(cwd: Path, home: Path | None = None) -> Config:
    """Load user-level then project-level config; the project level wins."""
    home = home if home is not None else Path.home()
    _load_env(home / ".moca" / ".env")

    user = _read_yaml(home / ".moca" / "config.yaml", "user config.yaml")
    project = _read_yaml(cwd / ".moca" / "config.yaml", ".moca/config.yaml")

    profiles = _build_profiles(user, "user config.yaml")
    profiles.update(_build_profiles(project, ".moca/config.yaml"))

    default_raw = project.get("default_profile", user.get("default_profile"))
    default_profile = str(default_raw) if default_raw is not None else None
    if default_profile is not None and default_profile not in profiles:
        raise ConfigError(f"default_profile '{default_profile}' is not a known profile")

    chain_raw = project.get("fallback_chain", user.get("fallback_chain", []))
    if not isinstance(chain_raw, list):
        raise ConfigError("fallback_chain must be a list")
    entries = cast(list[object], chain_raw)
    fallback_chain = [str(entry) for entry in entries]
    unknown = [name for name in fallback_chain if name not in profiles]
    if unknown:
        raise ConfigError(f"fallback_chain references unknown profiles: {unknown}")

    return Config(
        profiles=profiles,
        default_profile=default_profile,
        fallback_chain=fallback_chain,
        limits=_build_limits(project, user),
        safety=_build_safety(project, user),
        skills_dirs=_build_skills_dirs(project, user),
    )


def _build_safety(project: dict[str, object], user: dict[str, object]) -> SafetyPolicy:
    safety_raw = project.get("safety", user.get("safety", {}))
    if not isinstance(safety_raw, dict):
        raise ConfigError("safety must be a mapping")
    safety = cast(dict[str, object], safety_raw)

    allowed_raw = safety.get("allow")
    if allowed_raw is None:
        allowed_raw = list(DEFAULT_ALLOWED_TOOLS)
    ask_raw = safety.get("ask", [])
    denied_raw = safety.get("deny", [])
    deny_commands_raw = safety.get("deny_commands", [])
    extra_deny_raw = safety.get("extra_deny_patterns", [])
    path_rules_raw = safety.get("path_rules", {})

    if not isinstance(allowed_raw, list):
        raise ConfigError("safety.allow must be a list")
    if not isinstance(ask_raw, list):
        raise ConfigError("safety.ask must be a list")
    if not isinstance(denied_raw, list):
        raise ConfigError("safety.deny must be a list")
    if not isinstance(deny_commands_raw, list):
        raise ConfigError("safety.deny_commands must be a list")
    if not isinstance(extra_deny_raw, list):
        raise ConfigError("safety.extra_deny_patterns must be a list")
    if not isinstance(path_rules_raw, dict):
        raise ConfigError("safety.path_rules must be a mapping")

    allowed_tools = frozenset(str(t) for t in cast(list[object], allowed_raw))
    ask_tools = frozenset(str(t) for t in cast(list[object], ask_raw))
    denied_tools = frozenset(str(t) for t in cast(list[object], denied_raw))

    deny_commands: set[str] = set(DEFAULT_DENY_COMMANDS)
    deny_commands.update(str(c) for c in cast(list[object], deny_commands_raw))
    deny_commands.update(str(c) for c in cast(list[object], extra_deny_raw))

    path_rules: dict[str, dict[str, list[str]]] = {}
    for tool_name, rules in cast(dict[str, object], path_rules_raw).items():
        if not isinstance(rules, dict):
            raise ConfigError(f"safety.path_rules['{tool_name}'] must be a mapping")
        rules_mapping = cast(dict[str, object], rules)
        allow = rules_mapping.get("allow", [])
        deny = rules_mapping.get("deny", [])
        if not isinstance(allow, list) or not isinstance(deny, list):
            raise ConfigError(f"safety.path_rules['{tool_name}'] allow/deny must be lists")
        path_rules[str(tool_name)] = {
            "allow": [str(p) for p in cast(list[object], allow)],
            "deny": [str(p) for p in cast(list[object], deny)],
        }

    return SafetyPolicy(
        allowed_tools=allowed_tools,
        ask_tools=ask_tools,
        denied_tools=denied_tools,
        deny_commands=frozenset(deny_commands),
        path_rules=path_rules,
    )


def _build_limits(project: dict[str, object], user: dict[str, object]) -> Limits:
    limits_raw = project.get("limits", user.get("limits", {}))
    if not isinstance(limits_raw, dict):
        raise ConfigError("limits must be a mapping")
    limits = cast(dict[str, object], limits_raw)
    max_steps_raw = limits.get("max_steps", 100)
    tool_output_chars_raw = limits.get("tool_output_chars", 20_000)
    failure_warn_raw = limits.get("failure_warn", 3)
    failure_stop_raw = limits.get("failure_stop", 6)
    context_warn_pct_raw = limits.get("context_warn_pct", 80)
    try:
        max_steps = int(max_steps_raw)  # type: ignore[arg-type]
        tool_output_chars = int(tool_output_chars_raw)  # type: ignore[arg-type]
        failure_warn = int(failure_warn_raw)  # type: ignore[arg-type]
        failure_stop = int(failure_stop_raw)  # type: ignore[arg-type]
        context_warn_pct = int(context_warn_pct_raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            "limits: max_steps/tool_output_chars/failure_warn/"
            f"failure_stop/context_warn_pct must be integers ({exc})"
        ) from exc
    if max_steps < 1:
        raise ConfigError("limits: max_steps must be at least 1")
    if tool_output_chars < 1:
        raise ConfigError("limits: tool_output_chars must be at least 1")
    if not (1 <= failure_warn <= failure_stop):
        raise ConfigError("limits: failure_warn must be >= 1 and <= failure_stop")
    if not (1 <= context_warn_pct <= 100):
        raise ConfigError("limits: context_warn_pct must be between 1 and 100")
    return Limits(
        max_steps=max_steps,
        tool_output_chars=tool_output_chars,
        failure_warn=failure_warn,
        failure_stop=failure_stop,
        context_warn_pct=context_warn_pct,
    )


def _build_skills_dirs(project: dict[str, object], user: dict[str, object]) -> list[str]:
    """Skill directories: project overrides user; defaults ship last."""
    raw = project.get("skills", user.get("skills"))
    if raw is None:
        return list(DEFAULT_SKILLS_DIRS)
    if not isinstance(raw, dict):
        raise ConfigError("skills must be a mapping")
    raw_mapping = cast(dict[str, object], raw)
    dirs_raw = raw_mapping.get("dirs", DEFAULT_SKILLS_DIRS)
    if not isinstance(dirs_raw, list):
        raise ConfigError("skills.dirs must be a list")
    return [str(d) for d in cast(list[object], dirs_raw)]


def _read_yaml(path: Path, source: str) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{source}: malformed YAML ({exc})") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigError(f"{source}: top level must be a mapping")
    # YAML is untyped at the boundary; downstream code validates field by field.
    return cast(dict[str, object], loaded)


def _build_profiles(raw: dict[str, object], source: str) -> dict[str, ModelProfile]:
    profiles_raw = raw.get("profiles", {})
    if not isinstance(profiles_raw, dict):
        raise ConfigError(f"{source}: 'profiles' must be a mapping")
    profiles_mapping = cast(dict[str, object], profiles_raw)

    profiles: dict[str, ModelProfile] = {}
    for name, value in profiles_mapping.items():
        if not isinstance(value, dict):
            raise ConfigError(f"{source}: profile '{name}' must be a mapping")
        profile_raw = cast(dict[str, object], value)

        provider = str(profile_raw.get("provider", "openai-compatible"))
        base_url = profile_raw.get("base_url")
        model = profile_raw.get("model")
        api_key_env = profile_raw.get("api_key_env")
        if provider == "openai-compatible" and (not base_url or not model):
            raise ConfigError(f"{source}: profile '{name}' needs base_url and model")
        parameters_raw = profile_raw.get("parameters", {})
        if not isinstance(parameters_raw, dict):
            raise ConfigError(f"{source}: profile '{name}' parameters must be a mapping")
        parameters = cast(dict[str, object], parameters_raw)
        context_window_raw = profile_raw.get("context_window")
        context_window: int | None = None
        if context_window_raw is not None:
            try:
                context_window = int(context_window_raw)  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ConfigError(
                    f"{source}: profile '{name}' context_window must be an integer ({exc})"
                ) from exc
        profiles[name] = ModelProfile(
            name=name,
            provider=provider,
            base_url=str(base_url) if base_url else None,
            model=str(model) if model else None,
            api_key_env=str(api_key_env) if api_key_env else None,
            parameters=parameters,
            context_window=context_window,
        )
    return profiles


def _load_env(path: Path) -> None:
    """Seed os.environ from a .env file; existing environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, _, value = line.partition("=")
        value = value.strip()
        # dotenv convention: surrounding quotes are part of the syntax, not the value
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)
