# zabm pytest/conftest pyright pitfall

## Symptom

`pre-commit run --all-files` (pyright) reports `reportUnknownVariableType` / `reportUnknownImportSymbol` / `reportUnknownArgumentType` on names imported from `tests/conftest.py` into other test modules, e.g. `complete_procedure_lines`, `pdf_escape`.

## Root cause

`tests/` in zabm is a namespace package — it has no `tests/__init__.py`. Pyright's source roots include `src` and `tests`, but it cannot reliably trace re-exports through `conftest.py` (a special pytest module) across namespace-package module boundaries. A symbol imported into `conftest.py` from another test module and then re-imported from conftest by a third module becomes "unknown".

## Fix

Import each shared helper directly from its defining module instead of through conftest:

- PDF fixture writers (`write_fixture_pdf`, `pdf_escape`, `write_pdf_stream`, `write_pdf_objects`, `write_split_step_fixture_pdf`, `write_continued_split_step_fixture_pdf`, `write_wrapped_step_fixture_pdf`) live in `tests/fixtures.py` — import from `tests.fixtures`, not `conftest`.
- Helpers that conftest owns (`run_cli`, `prepare_source_fixture`, `prepare_procedure_fixture`, `complete_procedure_lines`, `korean_review`, `provider_server`, `download_and_ingest*`) are imported from `conftest` — conftest defines them, so pyright resolves them.
- `korean_review` (was `_korean_review`): shared conftest helpers must be public names; pyright's `reportPrivateUsage` fires on `_name` used outside its declaring module.

## Correct import shape (per module)

```
from conftest import run_cli, provider_server, prepare_source_fixture
from tests.fixtures import write_fixture_pdf, pdf_escape
```

Never do `from conftest import pdf_escape` when `pdf_escape` was itself imported into conftest from `tests.fixtures`.

Learned during zabm issue #15 consolidation (commits 5d7b969, 5a632ae). Full suite 295 passed after the fix.