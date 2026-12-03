"""cli: terminal I/O only — read input, render output. No harness logic here."""

from typing import Annotated

import typer
from rich.console import Console

from moca import __version__  # single-sourced from installed package metadata

app = typer.Typer(
    name="moca",
    help="Lightweight, skills-first coding agent for Debian Linux.",
    epilog=(
        "Planned in later slices: interactive REPL (the default run), --resume to "
        "reopen the latest session for this directory, /model and /transcript "
        "slash commands inside a session."
    ),
)
console = Console()


@app.callback(invoke_without_command=True)
def _cli(
    ctx: typer.Context,
    version: Annotated[
        bool, typer.Option("--version", "-V", help="Show the version and exit.")
    ] = False,
) -> None:
    """Run moca. With no arguments this will become the interactive REPL."""
    if version:
        console.print(f"moca {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        console.print("[dim]moca REPL: not implemented yet (later slice).[/dim]")


def main() -> None:
    app()
