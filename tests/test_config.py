"""Config seam: user→project resolution, .env loading, api key via env var name."""

import os
from pathlib import Path

import pytest

from moca.config import ConfigError, load_config, resolve_api_key
from moca.provider import ToolCall
from moca.safety import ToolContext


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


USER_CFG = """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://api.fast.example/v1
    model: fast-model
    api_key_env: FAST_API_KEY
default_profile: fast
fallback_chain: [fast]
"""

PROJECT_CFG = """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://project-wins.example/v1
    model: project-model
    api_key_env: PROJECT_API_KEY
default_profile: fast
"""


def test_loads_profile_from_user_level(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    write(home / ".moca" / "config.yaml", USER_CFG)
    cfg = load_config(project, home=home)
    assert "fast" in cfg.profiles
    assert cfg.profiles["fast"].base_url == "https://api.fast.example/v1"
    assert cfg.default_profile == "fast"


def test_project_level_wins_on_same_key(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    write(home / ".moca" / "config.yaml", USER_CFG)
    write(project / ".moca" / "config.yaml", PROJECT_CFG)
    cfg = load_config(project, home=home)
    assert cfg.profiles["fast"].base_url == "https://project-wins.example/v1"
    assert cfg.profiles["fast"].model == "project-model"


def test_profiles_merge_across_levels(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    write(home / ".moca" / "config.yaml", USER_CFG)
    write(
        project / ".moca" / "config.yaml",
        """
profiles:
  careful:
    provider: openai-compatible
    base_url: https://careful.example/v1
    model: careful-model
""",
    )
    cfg = load_config(project, home=home)
    assert set(cfg.profiles) == {"fast", "careful"}


def test_missing_files_are_not_errors(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "project", home=tmp_path / "home")
    assert cfg.profiles == {}
    assert cfg.default_profile is None
    assert cfg.fallback_chain == []


def test_malformed_yaml_raises_config_error(tmp_path: Path) -> None:
    write(tmp_path / "home" / ".moca" / "config.yaml", "profiles: [broken")
    with pytest.raises(ConfigError):
        load_config(tmp_path / "project", home=tmp_path / "home")


def test_api_key_env_holds_the_name_not_a_value(tmp_path: Path) -> None:
    home = tmp_path / "home"
    write(home / ".moca" / "config.yaml", USER_CFG)
    cfg = load_config(tmp_path / "project", home=home)
    assert cfg.profiles["fast"].api_key_env == "FAST_API_KEY"


def test_env_var_named_by_api_key_env_resolves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    write(home / ".moca" / "config.yaml", USER_CFG)
    cfg = load_config(tmp_path / "project", home=home)
    monkeypatch.setenv("FAST_API_KEY", "sk-secret")
    assert resolve_api_key(cfg.profiles["fast"]) == "sk-secret"


def test_dotenv_loaded_but_never_overrides_real_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    write(home / ".moca" / "config.yaml", USER_CFG)
    write(home / ".moca" / ".env", "FAST_API_KEY=from-dotenv\nOTHER_VAR=other\n")
    monkeypatch.setenv("FAST_API_KEY", "from-real-env")
    monkeypatch.delenv("OTHER_VAR", raising=False)
    load_config(tmp_path / "project", home=home)
    assert os.environ["FAST_API_KEY"] == "from-real-env"
    assert os.environ["OTHER_VAR"] == "other"


def test_dotenv_understands_export_prefixed_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    write(home / ".moca" / "config.yaml", USER_CFG)
    write(
        home / ".moca" / ".env",
        "export FAST_API_KEY=from-export-line\n",
    )
    monkeypatch.delenv("FAST_API_KEY", raising=False)
    load_config(tmp_path / "project", home=home)
    assert os.environ["FAST_API_KEY"] == "from-export-line"


def test_dotenv_strips_surrounding_quotes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    write(home / ".moca" / "config.yaml", USER_CFG)
    write(
        home / ".moca" / ".env",
        "export FAST_API_KEY=\"from-quoted-value\"\nexport OTHER_VAR='single-quoted'\n",
    )
    monkeypatch.delenv("FAST_API_KEY", raising=False)
    monkeypatch.delenv("OTHER_VAR", raising=False)
    load_config(tmp_path / "project", home=home)
    assert os.environ["FAST_API_KEY"] == "from-quoted-value"
    assert os.environ["OTHER_VAR"] == "single-quoted"


def test_unknown_default_profile_raises(tmp_path: Path) -> None:
    write(
        tmp_path / "home" / ".moca" / "config.yaml",
        "profiles: {}\ndefault_profile: ghost\n",
    )
    with pytest.raises(ConfigError):
        load_config(tmp_path / "project", home=tmp_path / "home")


def test_malformed_parameters_raise(tmp_path: Path) -> None:
    write(
        tmp_path / "home" / ".moca" / "config.yaml",
        """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://x.example/v1
    model: m
    parameters: [not, a, mapping]
default_profile: fast
""",
    )
    with pytest.raises(ConfigError):
        load_config(tmp_path / "project", home=tmp_path / "home")


def test_openai_compatible_profile_requires_base_url_and_model(tmp_path: Path) -> None:
    write(
        tmp_path / "home" / ".moca" / "config.yaml",
        """
profiles:
  broken:
    provider: openai-compatible
    model: only-model
default_profile: broken
""",
    )
    with pytest.raises(ConfigError):
        load_config(tmp_path / "project", home=tmp_path / "home")


class TestSafetyConfig:
    def test_default_safety_allows_read_only(self, tmp_path: Path) -> None:
        write(
            tmp_path / "home" / ".moca" / "config.yaml",
            """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://x.example/v1
    model: m
    api_key_env: FAST_API_KEY
default_profile: fast

""",
        )
        cfg = load_config(tmp_path / "project", home=tmp_path / "home")
        assert (
            cfg.safety.decide(
                ToolCall(id="t1", name="read", arguments="{}"),
                ToolContext(project_dir="."),
            )
            == "allow"
        )

    def test_safety_allow_deny_lists(self, tmp_path: Path) -> None:
        write(
            tmp_path / "home" / ".moca" / "config.yaml",
            """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://x.example/v1
    model: m
    api_key_env: FAST_API_KEY
default_profile: fast
safety:
  allow: [read, write]
  ask: [edit]
  deny_commands: ["rm -rf /"]
  extra_deny_patterns: ["sudo *"]

""",
        )
        ctx = ToolContext(project_dir=".")
        cfg = load_config(tmp_path / "project", home=tmp_path / "home")
        assert cfg.safety.decide(ToolCall(id="t1", name="write", arguments="{}"), ctx) == "allow"
        assert cfg.safety.decide(ToolCall(id="t1", name="edit", arguments="{}"), ctx) == "ask"
        assert (
            cfg.safety.decide(
                ToolCall(
                    id="t1",
                    name="bash",
                    arguments='{"command": "rm -rf /tmp/x"}',
                ),
                ctx,
            )
            == "deny"
        )
        assert (
            cfg.safety.decide(
                ToolCall(
                    id="t1",
                    name="bash",
                    arguments='{"command": "sudo rm -rf /tmp/x"}',
                ),
                ctx,
            )
            == "deny"
        )

    def test_safety_path_rules(self, tmp_path: Path) -> None:
        write(
            tmp_path / "home" / ".moca" / "config.yaml",
            """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://x.example/v1
    model: m
    api_key_env: FAST_API_KEY
default_profile: fast
safety:
  path_rules:
    write:
      allow: [src/**]
      deny: [secrets/*]

""",
        )
        ctx = ToolContext(project_dir=".")
        cfg = load_config(tmp_path / "project", home=tmp_path / "home")
        allowed = cfg.safety.decide(
            ToolCall(id="t1", name="write", arguments='{"path": "src/a.txt", "content": "x"}'),
            ctx,
        )
        assert allowed == "allow"
        denied = cfg.safety.decide(
            ToolCall(id="t1", name="write", arguments='{"path": "secrets/k.txt", "content": "x"}'),
            ctx,
        )
        assert denied == "deny"
