# Pyright strict pattern bank (Python src+tests)

Fixes that recurred while bringing the moca provider/config modules to pyright
strict (ticket #3, 2026-12-03). Pattern-first; each was a real loop that cost a
retry before being named.

## YAML/JSON boundary: cast once, validate after

`yaml.safe_load` (and `json.loads` on untyped payloads) return `Any`. Under
strict, every downstream access becomes "partially unknown". Fix at the single
boundary point, not at each access site:

```python
loaded: object = yaml.safe_load(text)
if not isinstance(loaded, dict):
    raise ConfigError(...)
raw = cast(dict[str, object], loaded)  # boundary cast; downstream validates per field
```

Per field: `value = raw.get("x")`, type-check (`isinstance(value, dict)`),
cast to the precise shape only where consumed.

## isinstance(x, dict) narrowing produces dict[Unknown, Unknown]

`usage_raw = chunk.get("usage")` followed by `if isinstance(usage_raw, dict):`
narrows to `dict[Unknown, Unknown]` — member access still errors. Annotate at
declaration with the precise type and prefer `is None` checks:

```python
usage_raw: dict[str, Any] | None = chunk.get("usage")
if usage_raw is not None:
    ...
```

A bare `x: object = chunk.get(...)` does NOT help — isinstance-narrowing
`object` to `dict` still yields `dict[Unknown, Unknown]`.

## dataclass mutable defaults: subscript the factory

`field(default_factory=dict)` is both a mutable-default error under strict and
typed `dict[Unknown, Unknown]`. Subscript the factory to match the annotation:

```python
parameters: dict[str, object] = field(default_factory=dict[str, object])
```

## JSON/SSE parsing loops: annotate locals as dict[str, Any]

In parsers that walk untyped payload shapes, annotate each extracted level once
(`chunk: dict[str, Any] = json.loads(data)`, `choice: dict[str, Any] =
choices[0]`, `delta: dict[str, Any] = ...`) and keep accumulator containers
typed (`tool_calls: dict[int, dict[str, str]]`).

## Test files count toward strict

This repo's pyright `include` covers `tests/`. Test helpers need the same
discipline:

- Parameterize every bare generic: `-> list[ProviderEvent]`,
  `scripts: list[list[ProviderEvent]]`, `captured: dict[str, Any]` — never bare
  `list`/`dict`.
- Union-narrow instead of attribute-guessing: `event = events[0]; assert
  isinstance(event, ToolCall); event.name` on a union type.
- Annotate pytest fixtures: `monkeypatch: pytest.MonkeyPatch` (bare fixture
  params are "unknown" under strict).

## Unused imports are strict errors

`reportUnusedImport` fires on imports kept "for later" (e.g. re-export
staging). Land the import in the same commit as its use, or drop it.
