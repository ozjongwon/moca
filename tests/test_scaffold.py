"""Smoke tests for the harness skeleton: entry point behavior and module layout."""

import importlib
import subprocess
import sys

from typer.testing import CliRunner

from moca import __version__
from moca.cli import app

# The eleven module packages from ARCHITECTURE.md.
MODULES = [
    "moca.cli",
    "moca.config",
    "moca.context",
    "moca.loop",
    "moca.provider",
    "moca.safety",
    "moca.sandbox",
    "moca.session",
    "moca.skills",
    "moca.tools",
    "moca.transcript",
]


def test_version_option_prints_version() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"moca {__version__}"


def test_help_runs_without_error() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "skills-first coding agent" in result.output


def test_all_module_packages_importable() -> None:
    for name in MODULES:
        assert importlib.import_module(name) is not None, f"cannot import {name}"


def test_console_script_entry_point_resolves() -> None:
    """`python -m moca --version` proves the entry module resolves like the script does."""
    proc = subprocess.run(
        [sys.executable, "-m", "moca", "--version"], capture_output=True, text=True
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == f"moca {__version__}"
