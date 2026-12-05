"""Session end-to-end with FakeProvider: the ticket's zero-network acceptance test."""

import json
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from moca import transcript
from moca.config import Config, ModelProfile, load_config
from moca.context import collect
from moca.loop import ApprovalEvent
from moca.provider import (
    AuthError,
    Done,
    FakeProvider,
    Provider,
    ProviderError,
    ProviderEvent,
    ProviderStreamError,
    RateLimitError,
    ServerError,
    TextDelta,
    ToolCall,
    Usage,
)
from moca.session import Session

PROFILE = ModelProfile(
    name="test",
    provider="openai-compatible",
    base_url="https://api.example.test/v1",
    model="fake-model",
)


def make_session(
    tmp_path: Path, scripts: list[list[ProviderEvent]]
) -> tuple[Session, FakeProvider]:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "AGENTS.md").write_text("# agents rules\n")
    provider = FakeProvider(scripts=scripts)
    session = Session(profile=PROFILE, provider=provider, project_dir=project)
    return session, provider


def test_turn_streams_text_and_builds_history(tmp_path: Path) -> None:
    session, _ = make_session(
        tmp_path,
        scripts=[
            [
                TextDelta(text="Hello"),
                TextDelta(text="!"),
                Done(stop_reason="end_turn", usage=Usage(input_tokens=4, output_tokens=2)),
            ]
        ],
    )
    reply = session.turn("hi")
    assert reply.reply == "Hello!"
    assert session.history == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hello!"},
    ]


def test_request_carries_context_files_in_system_prompt(tmp_path: Path) -> None:
    session, provider = make_session(tmp_path, scripts=[[Done(stop_reason="end_turn")]])
    session.turn("hi")
    system = provider.requests[0].system
    assert "You are moca" in system
    assert "# agents rules" in system


def test_second_turn_includes_conversation_history(tmp_path: Path) -> None:
    session, provider = make_session(
        tmp_path,
        scripts=[
            [TextDelta(text="first reply"), Done(stop_reason="end_turn")],
            [TextDelta(text="second reply"), Done(stop_reason="end_turn")],
        ],
    )
    session.turn("one")
    session.turn("two")
    second_request = provider.requests[1]
    assert second_request.messages == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "first reply"},
        {"role": "user", "content": "two"},
    ]


def test_startup_banner_shows_active_profile_and_skills_count(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    session = Session(profile=PROFILE, provider=FakeProvider(), project_dir=project)
    banner = session.banner()
    assert "Active profile: test" in banner
    assert "skills: 0" in banner


def test_tool_call_events_reach_on_event(tmp_path: Path) -> None:
    from moca.provider import ToolCall

    session, _ = make_session(
        tmp_path,
        scripts=[
            [
                ToolCall(id="t1", name="read", arguments='{"path": "a.py"}'),
                Done(stop_reason="tool_calls"),
            ],
            [Done(stop_reason="end_turn")],
        ],
    )
    seen: list[str] = []
    reply = session.turn("read a.py", on_event=lambda ev: seen.append(type(ev).__name__))
    # ticket #4: the loop dispatches the read-only tool and reports its result.
    assert "StepStart" in seen
    assert "ToolStart" in seen
    assert "ToolResultEvent" in seen
    assert "StepEnd" in seen
    assert reply.reply == ""  # no assistant text; the tool result feeds a further step


def test_config_loads_through_the_real_seam(tmp_path: Path) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    (home / ".moca").mkdir(parents=True)
    (home / ".moca" / "config.yaml").write_text(
        "profiles:\n  real:\n    provider: openai-compatible\n"
        "    base_url: https://x.example/v1\n    model: m\n"
        "default_profile: real\n"
    )
    cfg = load_config(project, home=home)
    assert cfg.default_profile == "real"
    assert collect(project) == []  # no context files in empty project


def test_limits_and_context_window_flow_from_config_into_session(tmp_path: Path) -> None:
    """Criterion 6: thresholds configurable under limits flow into Session/run_turn."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    (home / ".moca").mkdir(parents=True)
    (home / ".moca" / "config.yaml").write_text(
        "profiles:\n  real:\n    provider: openai-compatible\n"
        "    base_url: https://x.example/v1\n    model: m\n"
        "    context_window: 1000\n"
        "default_profile: real\n"
        "limits:\n"
        "  failure_warn: 2\n"
        "  failure_stop: 4\n"
        "  context_warn_pct: 70\n"
    )
    cfg = load_config(project, home=home)
    assert cfg.limits.failure_warn == 2
    assert cfg.limits.failure_stop == 4
    assert cfg.limits.context_warn_pct == 70
    assert cfg.profiles["real"].context_window == 1000

    # Session carries them through to run_turn.
    session = Session(
        profile=cfg.profiles["real"],
        provider=FakeProvider(scripts=[[Done(stop_reason="end_turn")]]),
        project_dir=project,
        limits=cfg.limits,
    )
    assert session.limits.failure_warn == 2
    assert session.limits.failure_stop == 4
    assert session.limits.context_warn_pct == 70
    assert session.profile.context_window == 1000


def test_transcript_approval_records_approved_decision(tmp_path: Path) -> None:

    from moca.provider import Done, ToolCall
    from moca.session import Session

    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "src").mkdir(exist_ok=True)
    (project / "src" / "app.py").write_text("value = 41\n")

    provider = FakeProvider(
        scripts=[
            [
                TextDelta(text="editing..."),
                ToolCall(
                    id="t1",
                    name="write",
                    arguments='{"path": "src/app.py", "content": "value = 42"}',
                ),
                Done(stop_reason="tool_calls"),
            ],
            [TextDelta(text="written"), Done(stop_reason="end_turn")],
        ]
    )
    session = Session(profile=PROFILE, provider=provider, project_dir=project)

    approved_events: list[bool] = []

    def on_approval(event: ApprovalEvent) -> bool:
        approved_events.append(event.approved)
        return True

    session.turn(
        "edit app.py",
        on_event=lambda ev: None,
        on_approval=on_approval,
    )

    # The transcript records the final (approved=True) decision.
    path = transcript.session_path(project)
    events = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    approval_events = [e for e in events if e["type"] == "approval"]
    assert approval_events, "no APPROVAL event recorded"
    assert approval_events[0]["data"]["approved"] is True
    assert (project / "src" / "app.py").read_text() == "value = 42"


class TestModelSwitch:
    """UC7: /model <profile> switches between OpenAI-compatible profiles."""

    def _make_config(self, tmp_path: Path) -> Config:
        home = tmp_path / "home"
        project = tmp_path / "project"
        (home / ".moca").mkdir(parents=True)
        (project / ".moca").mkdir(parents=True)
        (home / ".moca" / "config.yaml").write_text(
            "profiles:\n"
            "  fast:\n"
            "    provider: openai-compatible\n"
            "    base_url: https://api.z.ai/api/paas/v4\n"
            "    model: glm-5.3-flash\n"
            "    api_key_env: ZAI_API_KEY\n"
            "  careful:\n"
            "    provider: openai-compatible\n"
            "    base_url: https://api.deepseek.com/v1\n"
            "    model: deepseek-chat\n"
            "    api_key_env: DEEPSEEK_API_KEY\n"
            "    context_window: 1000\n"
            "default_profile: fast\n"
            "fallback_chain: [fast, careful]\n"
        )
        return load_config(project, home=home)

    def _make_session(
        self,
        tmp_path: Path,
        config: Config,
        profile_name: str = "fast",
        provider: Provider | None = None,
    ) -> tuple[Session, Config]:
        project = tmp_path / "project"
        project.mkdir(exist_ok=True)
        provider = provider or FakeProvider(
            scripts=[[TextDelta(text="reply"), Done(stop_reason="end_turn")]]
        )
        session = Session(
            profile=config.profiles[profile_name],
            provider=provider,
            project_dir=project,
            config=config,
            # Restrict discovery to the project's own skills dir so the
            # registry is deterministic regardless of the real ~/.moca/skills.
            skills_dirs=[".moca/skills"],
        )
        return session, config

    @staticmethod
    def _fake_build(provider: Provider) -> Callable[[ModelProfile], tuple[Provider, list[str]]]:
        """A typed stand-in for ``build_provider`` that always returns ``provider``."""

        def build(_profile: ModelProfile) -> tuple[Provider, list[str]]:
            return provider, []

        return build

    def test_model_switch_validates_and_switches_profile(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:

        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")

        # Script for the new profile's provider (a different base URL).
        new_provider = FakeProvider(
            scripts=[[TextDelta(text="switched reply"), Done(stop_reason="end_turn")]]
        )

        monkeypatch.setattr("moca.session.build_provider", self._fake_build(new_provider))

        result = session.turn("/model careful")

        assert "switched to profile 'careful'" in result.reply
        assert session.profile.name == "careful"
        # Transcript/append preserved: history carries over to the next step.
        reply = session.turn("ask something")
        assert reply.reply == "switched reply"

    def test_model_switch_appends_model_switch_event(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")

        new_provider = FakeProvider(scripts=[[Done(stop_reason="end_turn")]])
        monkeypatch.setattr("moca.session.build_provider", self._fake_build(new_provider))
        session.turn("/model careful")

        path = transcript.session_path(tmp_path / "project")
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        switches = [e for e in events if e["type"] == "model_switch"]
        # One at startup + one for the user switch.
        assert len(switches) == 2
        user_switch = switches[-1]
        assert user_switch["data"]["profile"] == "careful"
        assert user_switch["data"]["previous"] == "fast"
        assert user_switch["data"]["reason"] == "user"

    def test_model_switch_build_failure_leaves_session_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If build_provider fails, the switch must not half-apply (spec #3)."""
        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")
        original_provider = session.provider

        def boom(_profile: ModelProfile) -> tuple[Provider, list[str]]:
            raise RuntimeError("provider construction failed")

        monkeypatch.setattr("moca.session.build_provider", boom)

        with pytest.raises(RuntimeError, match="provider construction failed"):
            session.turn("/model careful")

        # Nothing mutated: still on 'fast', old provider, no model_switch appended.
        assert session.profile.name == "fast"
        assert session.provider is original_provider
        path = transcript.session_path(tmp_path / "project")
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        switches = [e for e in events if e["type"] == "model_switch"]
        assert len(switches) == 1  # only the startup event

    def test_turn_sets_context_used_from_last_step_input_tokens(self, tmp_path: Path) -> None:
        """context_used tracks the transcript size the next Step sends (UC7)."""
        project = tmp_path / "project"
        project.mkdir()
        provider = FakeProvider(
            scripts=[
                [
                    TextDelta(text="reply"),
                    Done(stop_reason="end_turn", usage=Usage(input_tokens=120, output_tokens=8)),
                ]
            ]
        )
        session = Session(profile=PROFILE, provider=provider, project_dir=project)
        session.turn("hi")
        # Input tokens of the last Step, not a cumulative sum of in+out.
        assert session.context_used == 120

    def test_model_switch_unknown_profile_lists_available(self, tmp_path: Path) -> None:
        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")

        result = session.turn("/model ghost")

        assert "error: unknown profile 'ghost'" in result.reply
        assert "Known profiles: careful, fast" in result.reply
        # Profile unchanged.
        assert session.profile.name == "fast"

    def test_model_switch_preserves_history_and_skills(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = self._make_config(tmp_path)
        # Plant two skills so "loaded skills preserved" is a real assertion.
        skills_dir = tmp_path / "project" / ".moca" / "skills"
        for name in ("alpha", "beta"):
            d = skills_dir / name
            d.mkdir(parents=True)
            skill_md = f"---\nname: {name}\ndescription: {name} skill\n---\nbody\n"
            (d / "SKILL.md").write_text(skill_md)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")
        assert set(session.skills) == {"alpha", "beta"}
        skills_before = session.skills
        skill_bodies_before = {n: s.body for n, s in session.skills.items()}

        session.turn("hello")
        assert session.history == [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "reply"},
        ]

        new_provider = FakeProvider(
            scripts=[[TextDelta(text="after switch"), Done(stop_reason="end_turn")]]
        )
        monkeypatch.setattr("moca.session.build_provider", self._fake_build(new_provider))
        session.turn("/model careful")
        assert session.profile.name == "careful"
        # The Skill Registry is the same object, unchanged, after the switch.
        assert session.skills is skills_before
        assert {n: s.body for n, s in session.skills.items()} == skill_bodies_before
        # History preserved across the switch.
        session.turn("again")
        last = session.history[-1]
        assert last == {"role": "assistant", "content": "after switch"}
        assert len(session.history) == 4  # user, assistant, user, assistant

    def test_model_switch_smaller_context_warning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")

        # Accumulate usage beyond the careful profile's 1000-token window.
        session.context_used = 1500

        new_provider = FakeProvider(scripts=[[Done(stop_reason="end_turn")]])
        monkeypatch.setattr("moca.session.build_provider", self._fake_build(new_provider))
        result = session.turn("/model careful")

        assert "warning" in result.reply.lower()
        assert "1000" in result.reply  # context window
        assert "1500" in result.reply  # current usage
        assert session.profile.name == "careful"

    def test_model_switch_no_warning_when_usage_within_window(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = self._make_config(tmp_path)
        session, _ = self._make_session(tmp_path, config, profile_name="fast")

        session.context_used = 500  # under careful's 1000 window

        new_provider = FakeProvider(scripts=[[Done(stop_reason="end_turn")]])
        monkeypatch.setattr("moca.session.build_provider", self._fake_build(new_provider))
        result = session.turn("/model careful")

        assert "warning" not in result.reply.lower()
        assert "switched to profile 'careful'" in result.reply

    def test_model_switch_verified_against_two_base_urls(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UC7: switching works against two distinct OpenAI-compatible base URLs
        with no code change between them (z.ai and deepseek).

        This exercises the *real* build_provider + OpenAICompatibleProvider
        for both profiles (no monkeypatch): the seam is real because both
        distinct endpoints resolve to the same adapter, differing only in
        base_url. No network call is made — we only inspect the client.
        """
        from moca.provider import OpenAICompatibleProvider
        from moca.session import build_provider

        config = self._make_config(tmp_path)
        # Ensure the keys resolve so no 'missing key' warning muddies the check.
        monkeypatch.setenv("ZAI_API_KEY", "test-zai-key")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")

        fast_provider, _ = build_provider(config.profiles["fast"])
        deepseek_provider, _ = build_provider(config.profiles["careful"])

        # Same wire format (one adapter), two distinct endpoints.
        assert isinstance(fast_provider, OpenAICompatibleProvider)
        assert isinstance(deepseek_provider, OpenAICompatibleProvider)
        assert type(fast_provider) is type(deepseek_provider)
        assert fast_provider.base_url == "https://api.z.ai/api/paas/v4"
        assert deepseek_provider.base_url == "https://api.deepseek.com/v1"

        # And the switch path actually swaps the session's provider between them.
        session, _ = self._make_session(tmp_path, config, profile_name="careful")
        session.turn("/model fast")
        assert isinstance(session.provider, OpenAICompatibleProvider)
        assert session.provider.base_url == "https://api.z.ai/api/paas/v4"
        assert session.profile.base_url == "https://api.z.ai/api/paas/v4"
        session.turn("/model careful")
        assert isinstance(session.provider, OpenAICompatibleProvider)
        assert session.provider.base_url == "https://api.deepseek.com/v1"
        assert session.profile.base_url == "https://api.deepseek.com/v1"

        # Both profiles reachable through the same switch path (no code change).


class TestTranscriptCommand:
    """UC10: /transcript renders the session's transcript readably."""

    def _make_session_with_transcript(
        self,
        tmp_path: Path,
        config: Config,
    ) -> tuple[Session, Config]:
        project = tmp_path / "project"
        project.mkdir(exist_ok=True)
        provider = FakeProvider(scripts=[[TextDelta(text="reply"), Done(stop_reason="end_turn")]])
        session = Session(
            profile=config.profiles["fast"],
            provider=provider,
            project_dir=project,
            config=config,
            skills_dirs=[".moca/skills"],
        )
        return session, config

    def test_transcript_renders_every_event_type(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A turn with a tool call + approval, then /transcript shows all events."""
        home = tmp_path / "home"
        project = tmp_path / "project"
        (home / ".moca").mkdir(parents=True)
        (project / ".moca").mkdir(parents=True)
        (home / ".moca" / "config.yaml").write_text(
            "profiles:\n"
            "  fast:\n    provider: fake\n"
            "  careful:\n    provider: fake\n"
            "default_profile: fast\n"
            "fallback_chain: [fast, careful]\n"
        )
        config = load_config(project, home=home)

        session, _ = self._make_session_with_transcript(tmp_path, config)

        # First a normal turn that writes a transcript event trail.
        (project / "src").mkdir(parents=True)
        provider = FakeProvider(
            scripts=[
                [
                    TextDelta(text="editing..."),
                    ToolCall(
                        id="t1",
                        name="write",
                        arguments='{"path": "src/app.py", "content": "value = 42"}',
                    ),
                    Done(stop_reason="tool_calls"),
                ],
                [TextDelta(text="written"), Done(stop_reason="end_turn")],
            ]
        )
        session.provider = provider

        approved: list[bool] = []

        def on_approval(event: ApprovalEvent) -> bool:
            approved.append(True)
            return True

        session.turn("write app.py", on_event=lambda ev: None, on_approval=on_approval)
        assert (project / "src" / "app.py").read_text() == "value = 42"

        # Now /transcript — should render every event type readably.
        out = session.turn("/transcript").reply

        assert f"Transcript for {project}" in out
        assert "[user] write app.py" in out
        assert '[tool_call] write({"path": "src/app.py", "content": "value = 42"})' in out
        assert "[tool_result] write ->" in out
        assert "written" in out
        assert "[approval] write -> approved=True" in out
        assert "[model_switch] Active profile: fast" in out

    def test_transcript_empty_when_no_events(self, tmp_path: Path) -> None:
        """A fresh session's /transcript reports no events rather than crashing."""
        home = tmp_path / "home"
        project = tmp_path / "project"
        (home / ".moca").mkdir(parents=True)
        (project / ".moca").mkdir(parents=True)
        (home / ".moca" / "config.yaml").write_text(
            "profiles:\n  fast:\n    provider: fake\ndefault_profile: fast\n"
        )
        config = load_config(project, home=home)
        session, _ = self._make_session_with_transcript(tmp_path, config)

        out = session.turn("/transcript").reply
        assert "(no transcript events yet)" not in out
        assert "[model_switch] Active profile: fast" in out

    def test_transcript_works_after_resume(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """UC10: works mid-session and after --resume — same transcript file."""
        home = tmp_path / "home"
        project = tmp_path / "project"
        (home / ".moca").mkdir(parents=True)
        (project / ".moca").mkdir(parents=True)
        (home / ".moca" / "config.yaml").write_text(
            "profiles:\n  fast:\n    provider: fake\ndefault_profile: fast\n"
        )
        config = load_config(project, home=home)

        session1, _ = self._make_session_with_transcript(tmp_path, config)
        session1.turn("one")

        # A second session against the same project dir resumes the same transcript.
        session2, _ = self._make_session_with_transcript(tmp_path, config)
        session2.turn("two")

        out = session2.turn("/transcript").reply
        assert "[user] one" in out
        assert "[user] two" in out
        assert "[model_switch] Active profile: fast" in out


class TestFallbackChain:
    """T11: Fallback Chain failover between profiles.

    Failover is automatic: when the Active Profile's provider raises a
    failover-triggering ProviderError (auth/rate-limit/server), the session
    walks ``config.fallback_chain`` in order, switches to the first reachable
    profile, records ``model_switch`` with the failure reason in the
    Transcript, and retries the Step. Chain exhausted -> clear error,
    transcript preserved, session ends cleanly.

    Uses scripted FakeProviders plus a monkeypatched ``build_provider`` that
    maps profile names to providers (no network).
    """

    def _make_config(self, tmp_path: Path) -> Config:
        home = tmp_path / "home"
        project = tmp_path / "project"
        (home / ".moca").mkdir(parents=True)
        (project / ".moca").mkdir(parents=True)
        (home / ".moca" / "config.yaml").write_text(
            """
profiles:
  fast:
    provider: openai-compatible
    base_url: https://api.fast.example/v1
    model: fast-model
    api_key_env: FAST_API_KEY
  careful:
    provider: openai-compatible
    base_url: https://api.careful.example/v1
    model: careful-model
    api_key_env: CAREFUL_API_KEY
  backup:
    provider: openai-compatible
    base_url: https://api.backup.example/v1
    model: backup-model
    api_key_env: BACKUP_API_KEY
default_profile: fast
fallback_chain: [fast, careful, backup]
"""
        )
        return load_config(project, home=home)

    def _make_session(
        self,
        tmp_path: Path,
        config: Config,
        profile_name: str = "fast",
        providers: Mapping[str, Provider] | None = None,
    ) -> tuple[Session, Config, Mapping[str, Provider] | None]:
        project = tmp_path / "project"
        project.mkdir(exist_ok=True)
        providers = providers or {}
        session = Session(
            profile=config.profiles[profile_name],
            provider=providers.get(profile_name, FakeProvider()),
            project_dir=project,
            config=config,
            skills_dirs=[".moca/skills"],
        )
        return session, config, providers

    @staticmethod
    def _build_map(
        providers: dict[str, FakeProvider],
    ) -> Callable[[ModelProfile], tuple[Provider, list[str]]]:
        def build(profile: ModelProfile) -> tuple[Provider, list[str]]:
            return providers[profile.name], []

        return build

    def _failover_providers(
        self,
        *,
        failing_script: list[ProviderEvent] | None = None,
        failing_errors: list[ProviderStreamError] | None = None,
        reachable_script: list[ProviderEvent] | None = None,
    ) -> dict[str, FakeProvider]:
        """fast fails (auth), careful succeeds, backup unused."""
        failing = failing_script or [
            TextDelta(text="partial"),
        ]
        reachable = reachable_script or [
            TextDelta(text="failover reply"),
            Done(stop_reason="end_turn"),
        ]
        fast = FakeProvider(scripts=[failing], errors=failing_errors or [])
        careful = FakeProvider(scripts=[reachable])
        backup = FakeProvider(
            scripts=[[TextDelta(text="backup reply"), Done(stop_reason="end_turn")]]
        )
        return {"fast": fast, "careful": careful, "backup": backup}

    def test_failover_auth_then_succeeds_on_first_reachable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AuthError on fast: walk chain -> careful handles the retry."""
        config = self._make_config(tmp_path)
        providers = self._failover_providers(
            failing_errors=[AuthError("HTTP 401: key rejected")],
        )
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        reply = session.turn("hello")

        assert reply.reply == "failover reply"
        assert session.profile.name == "careful"
        # fast was tried once (failed), careful was tried once (succeeded).
        assert len(providers["fast"].requests) == 1
        assert len(providers["careful"].requests) == 1
        assert len(providers["backup"].requests) == 0
        # The retried Step uses careful's model, not fast's stale model.
        assert providers["fast"].requests[0].model == "fast-model"
        assert providers["careful"].requests[0].model == "careful-model"

    def test_failover_records_model_switch_with_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The failover switch is recorded as model_switch with reason='failover'."""
        config = self._make_config(tmp_path)
        providers = self._failover_providers(
            failing_errors=[RateLimitError("HTTP 429: rate limited")],
        )
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        session.turn("hello")

        path = transcript.session_path(tmp_path / "project")
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        switches = [e for e in events if e["type"] == "model_switch"]
        # Startup event + one failover switch.
        assert len(switches) == 2
        failover = switches[-1]
        assert failover["data"]["profile"] == "careful"
        assert failover["data"]["previous"] == "fast"
        assert failover["data"]["reason"] == "failover"
        assert failover["data"]["failure_reason"] == "rate_limit"

    def test_failover_walks_chain_in_order(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """fast auth-fails, careful server-fails, backup succeeds."""
        config = self._make_config(tmp_path)
        fast = FakeProvider(scripts=[[]], errors=[AuthError("HTTP 401")])
        careful = FakeProvider(scripts=[[]], errors=[ServerError("HTTP 503")])
        backup = FakeProvider(
            scripts=[[TextDelta(text="backup wins"), Done(stop_reason="end_turn")]]
        )
        providers = {"fast": fast, "careful": careful, "backup": backup}
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        reply = session.turn("hello")

        assert reply.reply == "backup wins"
        assert session.profile.name == "backup"
        assert len(fast.requests) == 1
        assert len(careful.requests) == 1
        assert len(backup.requests) == 1

    def test_failover_chain_exhausted_raises_clear_error_preserves_transcript(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every profile fails -> ProviderError propagated, transcript preserved."""
        config = self._make_config(tmp_path)
        fast = FakeProvider(scripts=[[]], errors=[AuthError("HTTP 401")])
        careful = FakeProvider(scripts=[[]], errors=[RateLimitError("HTTP 429")])
        backup = FakeProvider(scripts=[[]], errors=[ServerError("HTTP 500")])
        providers = {"fast": fast, "careful": careful, "backup": backup}
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        with pytest.raises(ProviderError):
            session.turn("hello")

        # Session ends on the last-tried profile (backup), no successful switch.
        # Transcript still intact: startup model_switch + one failover
        # model_switch per failed profile (fast->careful auth, careful->backup
        # rate_limit), each recorded with reason='failover'.
        path = transcript.session_path(tmp_path / "project")
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        switches = [e for e in events if e["type"] == "model_switch"]
        # Startup + one failover switch per failed profile in the chain.
        assert len(switches) == 3
        assert switches[0]["data"]["profile"] == "fast"  # startup
        assert switches[1]["data"]["reason"] == "failover"
        assert switches[1]["data"]["failure_reason"] == "auth"
        assert switches[1]["data"]["profile"] == "careful"
        assert switches[2]["data"]["reason"] == "failover"
        assert switches[2]["data"]["failure_reason"] == "rate_limit"
        assert switches[2]["data"]["profile"] == "backup"
        assert session.profile.name == "backup"

    def test_non_failover_provider_error_not_swallowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A plain ProviderStreamError (connection) is not a failover trigger."""
        config = self._make_config(tmp_path)
        fast = FakeProvider(scripts=[[]], errors=[ProviderStreamError("connection reset")])
        providers = {"fast": fast}
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        with pytest.raises(ProviderStreamError, match="connection reset"):
            session.turn("hello")
        assert session.profile.name == "fast"

    def test_tool_model_noise_does_not_trigger_failover(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Criterion 1: tool/model noise (ProviderError subclass not in the
        trigger set) does not walk the chain."""
        config = self._make_config(tmp_path)

        class ToolNoise(ProviderError):
            """A ProviderError that is NOT a failover trigger (tool/model noise)."""

        fast = FakeProvider(scripts=[[]], errors=[ToolNoise("tool schema invalid")])
        providers = {"fast": fast}
        session, _, _ = self._make_session(
            tmp_path, config, profile_name="fast", providers=providers
        )

        monkeypatch.setattr("moca.session.build_provider", self._build_map(providers))

        with pytest.raises(ToolNoise, match="tool schema invalid"):
            session.turn("hello")
        assert session.profile.name == "fast"
