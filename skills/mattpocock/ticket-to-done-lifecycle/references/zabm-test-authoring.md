# zabm test-authoring quirks (pytest fixtures, probes, adapters)

Session-specific detail for writing tests in the zabm repo (/home/jc/Projects/zabm). Learned 2026-12-01 while implementing #1 (web-adapter integration) and #5 (acceptance-evidence pins).

## Fixture builders do NOT create their tmp subdirectory

`conftest.prepare_source_fixture`, `conftest.prepare_procedure_fixture`, and `test_cli_conflict.prepare_conflict_fixture` write files INTO the path you pass (e.g. `tmp_path / 'clar'`) but never `mkdir` it. In real tests pytest's `tmp_path` exists, so this is invisible — but any probe or script that nests a subdirectory under `tmp_path` must call `.mkdir()` first, or you get `FileNotFoundError: .../manual.pdf` from deep inside `pathlib._abc`. If you see that error under a fixture call, suspect the missing parent dir, not the fixture.

Example (probe context):

```python
def test_probe(tmp_path):
    (tmp_path / "clar").mkdir()
    manifest, evidence, data_dir = prepare_source_fixture(tmp_path / "clar")
```

## Cross-layout-corpus import chain forces probes into tests/

`tests/test_cli_conflict.py` imports `tests.fixtures` (via `test_cli_compatibility`), and several other modules import `conftest`. These resolve only under pytest's rootdir insertion:

- Running a probe file from `/tmp` with `-p no:cacheprovider --rootdir=...` FAILS with `ModuleNotFoundError: No module named 'conftest'`.
- Plain `python -c "import ..."` from repo root fails differently (`No module named 'tests'` — the known main-branch quirk).
- Working pattern: copy the probe INTO `tests/` (e.g. `tests/test_probe_scenarios.py`), run `./.venv/bin/python -m pytest tests/test_probe_scenarios.py -q -s`, delete it afterward. Keep it in `.gitignore`-safe territory (never commit it).

## Forcing a single test file serially

pyproject `addopts` includes `-n auto` (pytest-xdist). To run one file without workers:

```bash
./.venv/bin/python -m pytest tests/<file>.py -p no:xdist -o addopts=""
```

`-p no:xdist` alone fails because the addopts still inject `-n`. The `-o addopts=""` override plus `-p no:xdist` together are the reliable incantation.

## Web-adapter tests: clear ZABM_* on BOTH sides

`tests/test_cli_web_integration.py` uses a module-scoped `autouse` fixture `clean_zabm_environment` that `MonkeyPatch.delenv`s every `ZABM_*` variable. Reason: the CLI subprocess (via `run_cli`) inherits the test process env, so any `ZABM_OUTPUT_LANGUAGE=ko` or `ZABM_DEBUG=1` in the developer's shell would break the CLI↔web envelope equivalence assertions (the web server in-process sees the real `os.environ`, the subprocess sees the copy — they must agree). If you add a sibling adapter-comparison test, replicate that fixture or move it to conftest.

## HTTP request pattern without requests/httpx

`http.client.HTTPConnection` on 127.0.0.1 with a module-level `web_server` contextmanager (real `ZabmHTTPServer` on port 0, background thread, `shutdown/server_close/join(timeout=5)` teardown). For the 411 test (missing Content-Length), `http.client` always adds the header on `request()`, so use `putrequest`/`putheader`/`endheaders` to omit it — see `web_request(..., omit_content_length=True)` in the same file. Assert `set(payload) == {"error"}` to pin the error shape (no leakage of internals), and `payload.get("error")` (not `in`-and-index, which trips ruff RUF019).

## Tracked-artifact pinning pattern (#5)

`tests/test_acceptance_evidence.py` pins canonical evidence without re-running providers:

- Rebuild the artifact through the canonical code path (`build_acceptance_report`) and compare the whole JSON to the tracked file — catches threshold/scoring drift, not just format drift.
- Read checksum blocks out of the docs with a regex over fenced ```` ```text ```` blocks (`[0-9a-f]{64}  \S+` per line), keyed by path so duplicate listings must AGREE (setdefault + assert) rather than silently override.
- The handoff doc also checksums gitignored generated catalogs under bare names (`specifications.json`); filter to `data/`-prefixed paths when the test targets tracked files.
- Accept what the artifact honestly records: deepseek does not support seeds, so `seed_supported` is `false` in the tracked report — assert THAT, not an idealized `true`. (First draft asserted `true` and the run against real data corrected it.)
