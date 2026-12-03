"""context: finds and reads the project's Context Files for the system prompt.

Context Files: ``AGENTS.md``, ``CONTEXT.md``, and the repo's
``docs/agents/*.md``. Missing files are silently skipped (BRIEF UC1).
"""

from __future__ import annotations

from pathlib import Path

_ROOT_FILES = ("AGENTS.md", "CONTEXT.md")
_DOCS_DIR = "docs/agents"


def collect(cwd: Path) -> list[str]:
    """Return one text block per found Context File, in deterministic order."""
    blocks: list[str] = []
    for name in _ROOT_FILES:
        path = cwd / name
        if path.is_file():
            blocks.append(_block(f"{name}", path.read_text(encoding="utf-8")))
    docs_dir = cwd / _DOCS_DIR
    if docs_dir.is_dir():
        for path in sorted(docs_dir.glob("*.md")):
            blocks.append(_block(f"{_DOCS_DIR}/{path.name}", path.read_text(encoding="utf-8")))
    return blocks


def _block(source: str, body: str) -> str:
    return f'<context-file source="{source}">\n{body.strip()}\n</context-file>'
