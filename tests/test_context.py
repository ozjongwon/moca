"""Context seam: Context Files discovered and rendered; missing files silently skipped."""

from pathlib import Path

from moca.context import collect


def make_project(
    tmp_path: Path, *, agents: bool = True, ctx: bool = True, agents_docs: bool = True
) -> Path:
    project = tmp_path / "project"
    project.mkdir(parents=True)
    if agents:
        (project / "AGENTS.md").write_text("# agents rules\n")
    if ctx:
        (project / "CONTEXT.md").write_text("# glossary\n")
    if agents_docs:
        docs = project / "docs" / "agents"
        docs.mkdir(parents=True)
        (docs / "issue-tracker.md").write_text("# tracker\n")
        (docs / "domain.md").write_text("# domain\n")
    return project


def test_collects_all_present_context_files(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    blocks = collect(project)
    text = "\n".join(blocks)
    assert "# agents rules" in text
    assert "# glossary" in text
    assert "# tracker" in text
    assert "# domain" in text


def test_every_block_names_its_source_file(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    text = "\n".join(collect(project))
    assert "AGENTS.md" in text
    assert "docs/agents/issue-tracker.md" in text


def test_missing_files_are_silently_skipped(tmp_path: Path) -> None:
    project = make_project(tmp_path, agents=False, ctx=False, agents_docs=False)
    assert collect(project) == []


def test_partially_present_files_still_collect(tmp_path: Path) -> None:
    project = make_project(tmp_path, ctx=False, agents_docs=False)
    blocks = collect(project)
    assert len(blocks) == 1
    assert "# agents rules" in blocks[0]


def test_docs_agents_files_sorted_deterministically(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    blocks = collect(project)
    doc_blocks = [b for b in blocks if "docs/agents" in b]
    assert len(doc_blocks) == 2
    # alphabetical order: domain.md before issue-tracker.md, every run
    assert 'source="docs/agents/domain.md"' in doc_blocks[0]
    assert 'source="docs/agents/issue-tracker.md"' in doc_blocks[1]
