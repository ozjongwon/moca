"""cli: terminal I/O only — read input, render output. No harness logic here."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from moca import __version__, transcript
from moca.config import Config, ConfigError, ModelProfile, load_config
from moca.loop import (
    ApprovalEvent,
    GuardrailEvent,
    LoopEvent,
    ToolCall,
    ToolResultEvent,
    TurnResult,
)
from moca.provider import ProviderStreamError, TextDelta
from moca.session import Session, build_provider

app = typer.Typer(
    name="moca",
    help="Lightweight, skills-first coding agent for Debian Linux.",
    epilog=(
        "--resume reopens the latest transcript for this directory and "
        "continues the conversation with full history."
    ),
)
console = Console()

_QUIT_COMMANDS = {"/quit", "/exit", "/q"}


def _repl(resume: bool = False, profile_name: str | None = None, one_shot: bool = False) -> None:
    """Interactive session: banner, streamed replies, /quit to exit.

    With ``--resume``, replay the latest transcript for this directory
    into a live session (UC8): messages, Active Profile, and history are
    derived from the transcript alone. ``--profile`` overrides the restored
    Active Profile.

    ``--one-shot`` aborts with a non-zero exit when the Safety Policy asks
    for Approval (nothing pauses unattended).
    """
    try:
        config = load_config(Path.cwd())
    except ConfigError as exc:
        console.print(f"[red]config error: {exc}[/red]")
        raise typer.Exit(1) from exc

    project_dir = Path.cwd()
    profile: ModelProfile | None = None
    history: list[dict[str, str]] = []
    context_used = 0

    if resume:
        path = transcript.session_path(project_dir)
        messages, state = transcript.replay(path)
        if messages:
            history = messages
        # Transcript is truth: recover the context size the next Step will
        # send so the /model smaller-context warning works right after resume.
        context_used = int(state.get("context_used") or 0)
        # Restore Active Profile from the transcript unless no profile was
        # ever recorded (then fall back to the config default).
        restored = state.get("active_profile")
        if restored and restored in config.profiles:
            profile = config.profiles[restored]
        elif messages:
            console.print(
                "[yellow]no Active Profile in transcript — using default profile[/yellow]"
            )

    # --profile overrides the restored/default Active Profile (spec: "unless
    # overridden").
    if profile_name is not None:
        if profile_name not in config.profiles:
            console.print(
                f"[red]unknown profile '{profile_name}'.[/red] Known profiles: "
                f"{', '.join(sorted(config.profiles)) or 'none'}"
            )
            raise typer.Exit(1)
        profile = config.profiles[profile_name]

    if profile is None:
        profile = _default_profile(config)
    if profile is None:
        console.print(
            "[yellow]No Model Profiles configured.[/yellow] Add ~/.moca/config.yaml "
            "(or .moca/config.yaml) with a profiles: mapping and default_profile."
        )
        raise typer.Exit(1)

    provider, warnings = build_provider(profile)
    session = Session(
        profile=profile,
        provider=provider,
        project_dir=project_dir,
        limits=config.limits,
        safety=config.safety,
        config=config,
        history=history,
        skills_dirs=config.skills_dirs,
        context_used=context_used,
    )
    console.print(f"[bold]moca {__version__}[/bold] — {session.banner()}")
    for warning in warnings:
        console.print(f"[yellow]warning: {warning}[/yellow]")

    while True:
        try:
            user_text = console.input("[bold cyan]you> [/bold cyan]")
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not user_text.strip():
            continue
        if user_text.strip() in _QUIT_COMMANDS:
            break
        if not _stream_turn(session, user_text, one_shot=one_shot) and one_shot:
            raise typer.Exit(1)


def _stream_turn(session: Session, user_text: str, one_shot: bool = False) -> bool:
    """Stream one turn; returns False if one-shot auto-rejected an Approval."""

    rejected = False

    stripped = user_text.strip()

    console.print("[bold green]moca> [/bold green]", end="")
    guardrail_state: str | None = None  # last guardrail kind this turn

    def render(event: LoopEvent) -> None:
        nonlocal guardrail_state
        if isinstance(event, ToolCall):
            console.print(f"[dim]tool: {event.name}({event.arguments})[/dim]")
        elif isinstance(event, ToolResultEvent):
            # Read-only tools (read/glob/grep) are informational; skip their
            # results to keep the output quiet. bash results are redundant
            # after approval (the command was already shown), so skip those
            # too. Show errors and everything else.
            read_only = {"read", "glob", "grep", "bash"}
            if event.is_error or event.name not in read_only:
                console.print(f"[dim]tool result: {event.name}[/dim]")
        elif isinstance(event, TextDelta):
            console.print(event.text, end="")
        elif isinstance(event, GuardrailEvent):
            # Guardrail signals are shown to the user; failure_warn is a
            # hint the model can see too, context_stop ends the turn.
            console.print(f"\n[red]{event.message}[/red]")
            guardrail_state = event.kind

    def approve(event: ApprovalEvent) -> bool:
        """Render the command or diff and ask the user to approve or reject."""
        # Ensure previous output is flushed before we prompt, so the approve
        # line never runs into a trailing tool result or model text.
        console.file.flush()
        console.print()
        console.print("[bold yellow]Approval needed[/bold yellow]")
        console.print(f"[dim]tool: {event.name}[/dim]")
        console.print(f"[dim]arguments: {event.arguments}[/dim]")
        if event.name == "bash":
            # bash runs arbitrary shell commands (side-effecting), so it needs
            # approval even though the sandbox confines what it can touch.
            console.print("\n[bold]Command:[/bold]")
            console.print(event.diff or "(no changes)")
            console.print(
                "[dim]bash runs arbitrary shell commands; approval is required "
                "before anything executes.[/dim]"
            )
            console.print(
                '[dim]To skip approval for read-only commands, add "bash" to '
                "safety.allow in ~/.moca/config.yaml[/dim]"
            )
        else:
            console.print("\n[bold]Unified diff:[/bold]")
            console.print(event.diff or "(no changes)")
        if one_shot:
            console.print("\n[red]one-shot: auto-rejecting (would pause unattended)[/red]")
            nonlocal rejected
            rejected = True
            return False
        console.file.flush()
        answer = console.input("\n[bold cyan]approve? (y/N) — Enter rejects [/bold cyan]")
        return answer.strip().lower() in {"y", "yes"}

    try:
        result = session.turn(user_text, on_event=render, on_approval=approve)
    except ProviderStreamError as exc:
        console.print(f"\n[red]provider error: {exc}[/red]")
        return False
    console.print()
    # Harness-level slash commands (e.g. /model) return a confirmation string
    # instead of streaming a reply through ``render``; print it so the user
    # sees the outcome. Skill turns (/<skill>) stream their reply via render,
    # so they must not be printed again here.
    command, _, _ = stripped[1:].partition(" ")
    if command in {"model", "transcript"}:
        console.print(result.reply)
    # Per-turn status line: session stats derived from the Transcript /
    # TurnResult (ticket #15). Skipped for harness commands whose reply was
    # already printed, and for one-shot auto-rejections (turn ended early).
    if command not in {"model", "transcript"} and not rejected:
        console.print(_status_line(session, result, guardrail_state))
    return not rejected


def _status_line(session: Session, result: TurnResult, guardrail_state: str | None = None) -> str:
    """Render per-turn session stats (ticket #15).

    Everything here is derivable from the TurnResult + session state, never
    recomputed: step count, input+output tokens this turn, Active Profile, and
    guardrail state when active (failure count / context pct).
    """
    total_input = sum(u.input_tokens for u in result.steps_usage)
    total_output = sum(u.output_tokens for u in result.steps_usage)
    parts: list[str] = [
        f"steps={result.steps}",
        f"tokens={total_input}+{total_output}",
        f"profile={session.profile.name}",
    ]
    # Guardrail state only surfaces when it fired this turn.
    if guardrail_state:
        count_part = f" ({result.consecutive_failures}x)" if result.consecutive_failures else ""
        parts.append(f"guardrail={guardrail_state}{count_part}")
    elif result.stopped_at_cap:
        parts.append("guardrail=step_cap")
    if (
        session.profile.context_window
        and session.context_used
        and session.profile.context_window > 0
    ):
        pct = (session.context_used / session.profile.context_window) * 100
        context_part = (
            f"context={session.context_used}/{session.profile.context_window} ({pct:.0f}%)"
        )
        parts.append(context_part)
    return "[dim]" + "  ".join(parts) + "[/dim]"


def _default_profile(config: Config) -> ModelProfile | None:
    if config.default_profile is None:
        return None
    return config.profiles[config.default_profile]


@app.callback(invoke_without_command=True)
def _cli(
    ctx: typer.Context,
    version: Annotated[
        bool, typer.Option("--version", "-V", help="Show the version and exit.")
    ] = False,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            "-r",
            help="Reopen the latest transcript for this directory and continue.",
        ),
    ] = False,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            "-p",
            help="Active Model Profile to use (overrides transcript restore on --resume).",
        ),
    ] = None,
    one_shot: Annotated[
        bool,
        typer.Option(
            "--one-shot",
            help="Abort with non-zero exit when Approval is needed (no unattended pause).",
        ),
    ] = False,
) -> None:
    """Run moca. With no arguments this starts the interactive REPL."""
    if version:
        console.print(f"moca {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        _repl(resume=resume, profile_name=profile, one_shot=one_shot)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
