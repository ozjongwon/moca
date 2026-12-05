"""Skills module tests: discovery, describe, load, invoke, close matches."""

import json
from pathlib import Path

import pytest

from moca.config import DEFAULT_SKILLS_DIRS
from moca.skills import (
    Skill,
    build_registry,
    close_matches,
    describe,
    invoke,
    load,
)


def _write_skill(base: Path, category: str, name: str, body: str) -> None:
    (base / category / name).mkdir(parents=True, exist_ok=True)
    (base / category / name / "SKILL.md").write_text(body)


def test_discovers_skills_across_user_project_and_vendored_dirs(tmp_path: Path) -> None:
    user = tmp_path / "user"
    project = tmp_path / "project"
    vendored = tmp_path / "vendored"

    _write_skill(
        user, "cat", "shared", "---\nname: shared\ndescription: user shared\n---\n\nbody user"
    )
    _write_skill(
        user, "cat", "only-user", "---\nname: only-user\ndescription: only user\n---\n\nbody"
    )
    _write_skill(
        project,
        "cat",
        "shared",
        "---\nname: shared\ndescription: project shared\n---\n\nbody project",
    )
    _write_skill(
        project,
        "cat",
        "only-project",
        "---\nname: only-project\ndescription: only project\n---\n\nbody",
    )
    _write_skill(
        vendored,
        "cat",
        "only-vendored",
        "---\nname: only-vendored\ndescription: only vendored\n---\n\nbody",
    )

    registry = build_registry([str(project), str(user), str(vendored)])

    # project beats user on name clash (project dir listed first), vendored is fallback.
    assert registry["shared"].description == "project shared"
    assert registry["only-user"].description == "only user"
    assert registry["only-project"].description == "only project"
    assert registry["only-vendored"].description == "only vendored"
    assert set(registry) == {"shared", "only-user", "only-project", "only-vendored"}


def test_parses_frontmatter_fields(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(
        base,
        "cat",
        "tdd",
        """---
name: tdd
description: Test-driven development.
disable-model-invocation: true
argument-hint: <feature to implement>
---
# Test-Driven Development

Red -> green loop.
""",
    )
    registry = build_registry([str(base)])
    skill = registry["tdd"]
    assert skill.name == "tdd"
    assert skill.description == "Test-driven development."
    assert skill.disable_model_invocation is True
    assert skill.argument_hint == "<feature to implement>"
    assert skill.body.strip().startswith("# Test-Driven Development")


def test_skill_without_frontmatter_uses_folder_name(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    (base / "cat" / "plain").mkdir(parents=True, exist_ok=True)
    (base / "cat" / "plain" / "SKILL.md").write_text("Just a body, no frontmatter.")

    registry = build_registry([str(base)])
    skill = registry["plain"]
    assert skill.name == "plain"
    assert skill.description == ""
    assert skill.body == "Just a body, no frontmatter."


def test_describe_renders_names_and_descriptions(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(
        base, "c", "alpha", "---\nname: alpha\ndescription: first skill\n---\n\nbody alpha"
    )
    _write_skill(base, "c", "beta", "---\nname: beta\ndescription: second skill\n---\n\nbody beta")

    rendered = describe(build_registry([str(base)]))

    assert "/alpha: first skill" in rendered
    assert "/beta: second skill" in rendered
    assert "body alpha" not in rendered  # Progressive Disclosure: no bodies


def test_describe_empty_registry_is_empty_string() -> None:
    assert describe({}) == ""


def test_load_returns_skill_by_name(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(base, "c", "alpha", "---\nname: alpha\ndescription: first\n---\n\nbody alpha")
    registry = build_registry([str(base)])
    assert load(registry, "alpha").name == "alpha"


def test_load_unknown_raises_with_close_matches(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(base, "c", "grilling", "---\nname: grilling\ndescription: grill\n---\n\nbody")
    _write_skill(base, "c", "grill-me", "---\nname: grill-me\ndescription: grill me\n---\n\nbody")
    registry = build_registry([str(base)])

    with pytest.raises(KeyError, match="unknown skill"):
        load(registry, "gril")
    with pytest.raises(KeyError, match="Did you mean"):
        load(registry, "gril")


def test_close_matches_returns_up_to_four(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    for i in range(6):
        _write_skill(base, "c", f"skill-{i}", f"---\nname: skill-{i}\ndescription: d{i}\n---\n\nb")
    registry = build_registry([str(base)])
    matches = close_matches("skill-1", registry)
    assert len(matches) <= 4
    assert "skill-1" in matches


def test_invoke_returns_body_plus_args(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(
        base,
        "c",
        "tdd",
        "---\nname: tdd\ndescription: TDD\n---\n\n# TDD body here",
    )
    registry = build_registry([str(base)])
    text = invoke(registry, "tdd", "fix login bug")
    assert text.startswith("# Skill: tdd")
    assert "TDD" in text
    assert "# TDD body here" in text
    assert "Arguments: fix login bug" in text


def test_invoke_without_args_still_works(tmp_path: Path) -> None:
    base = tmp_path / "skills"
    _write_skill(
        base,
        "c",
        "tdd",
        "---\nname: tdd\ndescription: TDD\n---\n\n# TDD body here",
    )
    registry = build_registry([str(base)])
    text = invoke(registry, "tdd", "")
    assert "# TDD body here" in text
    assert "Arguments:" not in text


def test_build_registry_uses_defaults_when_no_dirs(tmp_path: Path) -> None:
    # Nonexistent dirs are skipped silently.
    registry = build_registry(["/does/not/exist", str(tmp_path / "also-missing")])
    assert registry == {}


def test_default_skills_dirs_are_non_empty() -> None:
    assert DEFAULT_SKILLS_DIRS


def test_vendored_mattpocock_skills_discover_all_forty() -> None:
    """The vendored tree ships 40 skills (ticket #9 acceptance)."""
    registry = build_registry(["skills/mattpocock"])
    assert len(registry) == 40
    for expected in ("tdd", "grilling", "code-review", "to-tickets", "implement"):
        assert expected in registry


def test_skill_load_records_in_transcript(tmp_path: Path) -> None:
    """Slash invocation records a skill_load event (UC5)."""
    from moca import transcript
    from moca.config import ModelProfile
    from moca.provider import Done, FakeProvider, TextDelta
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir()
    profile = ModelProfile(
        name="test", provider="openai-compatible", base_url="https://x.example/v1", model="m"
    )
    abs_skills = str(Path("skills/mattpocock").resolve())
    session = Session(
        profile=profile,
        provider=FakeProvider(
            scripts=[[TextDelta(text="skill ran"), Done(stop_reason="end_turn")]]
        ),
        project_dir=project,
        skills_dirs=[abs_skills],
    )
    reply = session.turn("/tdd fix login bug")
    assert reply.reply == "skill ran"

    events = [
        line
        for line in transcript.session_path(project).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    types = [json.loads(line)["type"] for line in events]
    assert "skill_load" in types
    skill_loads = [json.loads(line) for line in events if json.loads(line)["type"] == "skill_load"]
    assert skill_loads[0]["data"]["skill"] == "tdd"
    assert skill_loads[0]["data"]["arguments"] == "fix login bug"


def test_unknown_slash_skill_returns_helpful_error(tmp_path: Path) -> None:
    from moca.config import ModelProfile
    from moca.provider import Done, FakeProvider
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir()
    profile = ModelProfile(
        name="test", provider="openai-compatible", base_url="https://x.example/v1", model="m"
    )
    abs_skills = str(Path("skills/mattpocock").resolve())
    session = Session(
        profile=profile,
        provider=FakeProvider(scripts=[[Done(stop_reason="end_turn")]]),
        project_dir=project,
        skills_dirs=[abs_skills],
    )
    reply = session.turn("/nope-skill")
    assert "unknown skill" in reply.reply
    assert "Did you mean" in reply.reply


def test_session_banner_shows_discovered_count(tmp_path: Path) -> None:
    from moca.config import ModelProfile
    from moca.provider import FakeProvider
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir()
    profile = ModelProfile(
        name="test", provider="openai-compatible", base_url="https://x.example/v1", model="m"
    )
    abs_skills = str(Path("skills/mattpocock").resolve())
    session = Session(
        profile=profile,
        provider=FakeProvider(),
        project_dir=project,
        skills_dirs=[abs_skills],
    )
    assert "skills: 40" in session.banner()
    assert "Active profile: test" in session.banner()


def test_session_banner_zero_when_no_skills(tmp_path: Path) -> None:
    from moca.config import ModelProfile
    from moca.provider import FakeProvider
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir()
    profile = ModelProfile(
        name="test", provider="openai-compatible", base_url="https://x.example/v1", model="m"
    )
    session = Session(profile=profile, provider=FakeProvider(), project_dir=project)
    assert "skills: 0" in session.banner()


def test_tool_registry_includes_skill_tool(tmp_path: Path) -> None:
    from moca.tools import ToolContext, create_default_tools

    registry = create_default_tools(
        tmp_path,
        skills={
            "tdd": Skill(
                name="tdd",
                description="TDD",
                disable_model_invocation=False,
                argument_hint=None,
                path=Path("x"),
                body="body",
            )
        },
    )
    assert "skill" in {t.name for t in registry}
    skill_tool = registry["skill"]
    result = skill_tool.run({"name": "tdd"}, ToolContext(project_dir=tmp_path))
    assert "# Skill: tdd" in result
    assert "body" in result


def test_skill_tool_unknown_name_lists_close_matches(tmp_path: Path) -> None:
    from moca.tools import ToolContext, create_default_tools

    registry = create_default_tools(
        tmp_path,
        skills={
            "tdd": Skill(
                name="tdd",
                description="TDD",
                disable_model_invocation=False,
                argument_hint=None,
                path=Path("x"),
                body="body",
            )
        },
    )
    skill_tool = registry["skill"]
    result = skill_tool.run({"name": "td"}, ToolContext(project_dir=tmp_path))
    assert "unknown skill" in result
    assert "Did you mean: tdd" in result


def test_skill_tool_refuses_disable_model_invocation_skill(tmp_path: Path) -> None:
    """UC6: skills flagged disable-model-invocation are user-invoked only — the
    model must not be able to load them via the `skill` Tool."""
    from moca.tools import ToolContext, create_default_tools

    registry = create_default_tools(
        tmp_path,
        skills={
            "tdd": Skill(
                name="tdd",
                description="TDD",
                disable_model_invocation=True,
                argument_hint=None,
                path=Path("x"),
                body="body",
            )
        },
    )
    skill_tool = registry["skill"]
    result = skill_tool.run({"name": "tdd"}, ToolContext(project_dir=tmp_path))
    assert "not available to the model" in result
    assert "disable-model-invocation" in result
    assert "/tdd" in result


def test_skill_tool_records_skill_load_in_transcript(tmp_path: Path) -> None:
    """UC6: a model-invoked Skill Load is noted in the session transcript."""
    from moca import transcript
    from moca.tools import ToolContext, create_default_tools

    registry = create_default_tools(
        tmp_path,
        skills={
            "tdd": Skill(
                name="tdd",
                description="TDD",
                disable_model_invocation=False,
                argument_hint=None,
                path=Path("x"),
                body="# TDD body",
            )
        },
    )
    skill_tool = registry["skill"]
    result = skill_tool.run({"name": "tdd"}, ToolContext(project_dir=tmp_path))
    assert "# TDD body" in result

    events = [
        json.loads(line)
        for line in transcript.session_path(tmp_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    skill_loads = [e for e in events if e["type"] == "skill_load"]
    assert skill_loads
    assert skill_loads[0]["data"]["skill"] == "tdd"
    assert skill_loads[0]["data"]["arguments"] == ""


def test_config_skills_dirs_parse_from_yaml(tmp_path: Path) -> None:
    from moca.config import load_config

    home = tmp_path / "home"
    project = tmp_path / "project"
    (home / ".moca").mkdir(parents=True)
    (home / ".moca" / "config.yaml").write_text(
        "profiles:\n  fast:\n    provider: openai-compatible\n"
        "    base_url: https://x.example/v1\n    model: m\n"
        "default_profile: fast\n"
        "skills:\n  dirs: [~/.moca/skills, skills/]\n"
    )
    cfg = load_config(project, home=home)
    assert cfg.skills_dirs == ["~/.moca/skills", "skills/"]


def test_config_skills_dirs_defaults_to_shipped_defaults(tmp_path: Path) -> None:
    from moca.config import load_config

    cfg = load_config(tmp_path / "project", home=tmp_path / "home")
    assert cfg.skills_dirs == list(DEFAULT_SKILLS_DIRS)


def test_describe_excludes_disable_model_invocation_skills(tmp_path: Path) -> None:
    """User-invoked skills (disable-model-invocation) stay out of the model's
    menu but remain loadable by name."""
    base = tmp_path / "skills"
    _write_skill(
        base,
        "c",
        "tdd",
        """---
name: tdd
description: TDD
disable-model-invocation: true
---

# TDD body""",
    )
    _write_skill(
        base,
        "c",
        "grilling",
        """---
name: grilling
description: Grill a plan
---

# Grilling body""",
    )
    registry = build_registry([str(base)])
    rendered = describe(registry)

    assert "/grilling: Grill a plan" in rendered
    assert "/tdd" not in rendered  # user-invoked skill hidden from the menu


def test_describe_returns_empty_when_all_skills_user_invoked(tmp_path: Path) -> None:
    """When every skill is user-invoked only, describe() yields nothing — the
    model sees no skills menu (Progressive Disclosure)."""
    base = tmp_path / "skills"
    _write_skill(
        base,
        "c",
        "teach",
        """---
name: teach
description: Teach a skill
disable-model-invocation: true
---

# Teach body""",
    )
    registry = build_registry([str(base)])
    assert describe(registry) == ""


def test_describe_still_exposes_names_and_descriptions_only(tmp_path: Path) -> None:
    """Progressive Disclosure: bodies never appear in the menu."""
    base = tmp_path / "skills"
    _write_skill(
        base,
        "c",
        "alpha",
        """---
name: alpha
description: first skill
---

body alpha secret""",
    )
    registry = build_registry([str(base)])
    rendered = describe(registry)

    assert "/alpha: first skill" in rendered
    assert "body alpha secret" not in rendered


def test_fake_provider_self_directed_skill_load(tmp_path: Path) -> None:
    """FakeProvider self-directed skill load end-to-end (UC6): the model calls
    the `skill` Tool, the body is loaded, a `skill_load` event is recorded,
    and the model can then act on the loaded skill."""
    from moca import transcript
    from moca.config import ModelProfile
    from moca.loop import ApprovalEvent
    from moca.provider import Done, FakeProvider, TextDelta, ToolCall
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir()
    profile = ModelProfile(
        name="test",
        provider="openai-compatible",
        base_url="https://x.example/v1",
        model="m",
    )
    abs_skills = str(Path("skills/mattpocock").resolve())

    # Step 1: the model wants to load the `tdd` skill. Step 2: it acts on the
    # loaded skill body and replies.
    scripts = [
        [
            ToolCall(
                id="t1",
                name="skill",
                arguments='{"name": "tdd"}',
            ),
            Done(stop_reason="tool_calls"),
        ],
        [
            TextDelta(text="Loaded TDD — will proceed red-green."),
            Done(stop_reason="end_turn"),
        ],
    ]
    session = Session(
        profile=profile,
        provider=FakeProvider(scripts=scripts),
        project_dir=project,
        skills_dirs=[abs_skills],
    )
    approved: list[bool] = []

    def on_approval(event: ApprovalEvent) -> bool:
        approved.append(True)
        return True

    reply = session.turn("implement login with tests", on_approval=on_approval)

    assert reply.reply == "Loaded TDD — will proceed red-green."
    assert approved == [True]

    events = [
        json.loads(line)
        for line in transcript.session_path(project).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    skill_loads = [e for e in events if e["type"] == "skill_load"]
    assert skill_loads
    assert skill_loads[0]["data"]["skill"] == "tdd"
    assert skill_loads[0]["data"]["arguments"] == ""
