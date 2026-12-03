"""cli: terminal I/O only — read input, render output. No harness logic here."""

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from moca import __version__
from moca.config import Config, ConfigError, ModelProfile, load_config
from moca.loop import LoopEvent, ToolCall, ToolResultEvent
from moca.provider import ProviderStreamError, TextDelta
from moca.session import Session, build_provider

app = typer.Typer(
    name="moca",
    help="Lightweight, skills-first coding agent for Debian Linux.",
    epilog=(
        "Planned in later slices: --resume to reopen the latest session for this "
        "directory, /model and /transcript slash commands inside a session."
    ),
)
console = Console()

_QUIT_COMMANDS = {"/quit", "/exit", "/q"}


@app.callback(invoke_without_command=True)
def _cli(
    ctx: typer.Context,
    version: Annotated[
        bool, typer.Option("--version", "-V", help="Show the version and exit.")
    ] = False,
) -> None:
    """Run moca. With no arguments this starts the interactive REPL."""
    if version:
        console.print(f"moca {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        _repl()


def _repl() -> None:
    """Interactive session: banner, streamed replies, /quit to exit."""
    try:
        config = load_config(Path.cwd())
    except ConfigError as exc:
        console.print(f"[red]config error: {exc}[/red]")
        raise typer.Exit(1) from exc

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
        project_dir=Path.cwd(),
        limits=config.limits,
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
        _stream_turn(session, user_text)


def _stream_turn(session: Session, user_text: str) -> None:
    def render(event: LoopEvent) -> None:
        if isinstance(event, ToolCall):
            console.print(f"[dim]tool: {event.name}({event.arguments})[/dim]")
        elif isinstance(event, ToolResultEvent):
            console.print(f"[dim]tool result: {event.name}[/dim]")
        elif isinstance(event, TextDelta):
            console.print(event.text, end="")

    console.print("[bold green]moca> [/bold green]", end="")
    try:
        session.turn(user_text, on_event=render)
    except ProviderStreamError as exc:
        console.print(f"\n[red]provider error: {exc}[/red]")
        return
    console.print()


def _default_profile(config: Config) -> ModelProfile | None:
    if config.default_profile is None:
        return None
    return config.profiles[config.default_profile]


def main() -> None:
    app()


if __name__ == "__main__":
    main()
