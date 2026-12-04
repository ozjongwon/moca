"""sandbox: runs bash Tool Calls inside bubblewrap with timeouts and output caps.

The project directory is writable; the rest of the filesystem is read-only;
network is off unless allowed in config. bubblewrap (bwrap) is assumed
present on the host (Debian constraint, BRIEF.md).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

TRUNCATION_MARKER = "... [truncated: showing first {shown} of {total} characters]"


@dataclass(frozen=True)
class RunResult:
    """The result of running one command inside the sandbox.

    ``truncated`` is True when stdout or stderr was cut past ``output_cap``.
    """

    exit_code: int
    stdout: str
    stderr: str
    truncated: bool = False


@dataclass(frozen=True)
class SandboxOpts:
    """Options for a sandboxed run."""

    project_dir: Path
    timeout_s: int
    network: bool = False
    output_cap: int = 20_000


class SandboxError(Exception):
    """The sandbox itself could not run the command (e.g. bwrap missing)."""


def _truncate(text: str, cap: int) -> tuple[str, bool]:
    """Cut ``text`` to ``cap`` characters, appending a clear marker.

    Returns the (possibly shortened) text and whether it was truncated.
    """
    if cap <= 0 or len(text) <= cap:
        return text, False
    marker = TRUNCATION_MARKER.format(shown=cap, total=len(text))
    return text[:cap] + "\n" + marker, True


def run(command: str, opts: SandboxOpts) -> RunResult:
    """Run ``command`` inside a bubblewrap sandbox and return the result.

    The project directory is bind-mounted writable at its real path and the
    process is ``--chdir``'d into it. The rest of the filesystem is mounted
    read-only; a fresh /dev, /proc and /tmp are provided. Network is
    disabled unless ``opts.network`` is set.
    """
    root = opts.project_dir.resolve()

    bwrap = [
        "bwrap",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(root),
        str(root),
        "--chdir",
        str(root),
    ]
    if not opts.network:
        bwrap.append("--unshare-net")
    bwrap += ["--", "bash"]

    try:
        proc = subprocess.run(
            bwrap,
            input=command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=opts.timeout_s,
        )
    except FileNotFoundError as exc:
        raise SandboxError(
            "bubblewrap (bwrap) is not installed; install it to use the bash tool"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        stdout = cast(str, exc.stdout if isinstance(exc.stdout, str) else "")
        stderr = cast(str, exc.stderr if isinstance(exc.stderr, str) else "")
        timeout_note = f"\n[moca] command timed out after {opts.timeout_s}s\n"
        stderr = (stderr + timeout_note) if stderr else timeout_note
        out_stdout, stdout_cut = _truncate(stdout, opts.output_cap)
        out_stderr, stderr_cut = _truncate(stderr, opts.output_cap)
        return RunResult(
            exit_code=124,
            stdout=out_stdout,
            stderr=out_stderr,
            truncated=stdout_cut or stderr_cut,
        )

    out_stdout, stdout_cut = _truncate(proc.stdout or "", opts.output_cap)
    out_stderr, stderr_cut = _truncate(proc.stderr or "", opts.output_cap)
    return RunResult(
        exit_code=proc.returncode,
        stdout=out_stdout,
        stderr=out_stderr,
        truncated=stdout_cut or stderr_cut,
    )
