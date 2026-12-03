"""cli: terminal I/O only — read input, render output. No harness logic here."""

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from moca import __version__
from moca.config import Config, ConfigError, ModelProfile, load_config, resolve_api_key
from moca.provider import (
    FakeProvider,
    OpenAICompatibleProvider,
    Provider,
    ProviderStreamError,
)
from moca.session import Session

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

    profile = _resolve_default_profile(config)
    if profile is None:
        console.print(
            "[yellow]No Model Profiles configured.[/yellow] Add ~/.moca/config.yaml "
            "(or .moca/config.yaml) with a profiles: mapping and default_profile."
        )
        raise typer.Exit(1)

    provider = _build_provider(profile)
    session = Session(profile=profile, provider=provider, project_dir=Path.cwd())
    console.print(f"[bold]moca {__version__}[/bold] — {session.banner()}")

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
    console.print("[bold green]moca> [/bold green]", end="")
    try:
        session.turn(user_text, on_text=lambda chunk: console.print(chunk, end=""))
    except ProviderStreamError as exc:
        console.print(f"\n[red]provider error: {exc}[/red]")
        return
    console.print()


def _resolve_default_profile(config: Config) -> ModelProfile | None:
    if config.default_profile is None:
        return None
    return config.profiles[config.default_profile]


def _build_provider(profile: ModelProfile) -> Provider:
    if profile.provider == "fake":
        from moca.provider import Done, TextDelta

        return FakeProvider(
            scripts=[
                [
                    TextDelta(
                        text="moca is running with the fake provider "
                        "(no model configured — see ~/.moca/config.yaml)."
                    ),
                    Done(stop_reason="end_turn"),
                ]
            ]
        )
    api_key = resolve_api_key(profile)
    if profile.provider == "openai-compatible" and api_key is None:
        console.print(
            f"[yellow]Warning: no API key found for env var "
            f"{profile.api_key_env!r}; calls will fail with auth errors.[/yellow]"
        )
    return OpenAICompatibleProvider(
        base_url=profile.base_url or "",
        api_key=api_key,
        default_parameters=dict(profile.parameters),
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
