# Rule measurement

`scripts/measure.py` measures two things:

- **Recall** on labelled weak tests (`make measure`). Also run by `tests/test_corpus.py`.
- **Firing rate** on pinned healthy suites (`make measure-negatives`). Static rules only.

## Positive corpus

`corpus/positives/test_agent_patterns.py`. Every test passes when run. Each
has one label above its `def` or decorators:

| Label | Meaning | Fails `make measure` when |
|---|---|---|
| `# expect: rule.a, rule.b` | these rules must fire | one is missing, or another rule fires |
| `# expect: gap:<name>` | real defect, no rule yet | never (listed as a gap) |
| `# expect: ok` | healthy control | any WARNING or ERROR fires |

Runs under `--review` with all severities, so runtime rules count. `vacuity.*`
labels are dropped on Python < 3.12.

## Negative corpus

attrs, click, httpx and requests at pinned commits (`NEGATIVES` in the
script), fetched into `.corpus-cache/`. Test files are parsed, not imported:
no third-party code runs. Findings there are not automatically false
positives. Sample them with `--show RULE` and label by hand.

## Results, 2026-12-13

2,197 tests in the negative corpus.

### Fixed from this measurement

| Rule | Before | After | Cause |
|---|---|---|---|
| `isolation.class_attr_modification` | 85 | 7 | Writes through a nested function's parameter, or to a nested def/class, were treated as module state. The 7 left write `attrs._config` or `sys.stdout`. |
| `assertions.trivial` | 28 | 5 | `C(1) == C(1)` builds two objects and exercises `__eq__`. Comparisons containing a call are now exempt (24 hits). The new `x is x` check adds 1 (`e1 is e1`). The other 4 are `x == x` reflexivity checks in attrs' own `__eq__` tests, kept at ERROR: 1.8 per 1k tests, all in an equality library, suppressible. |

WARNING+ findings fell from 397 to 276.

### New rule: `assertions.existence_only` (INFO)

Recall: 5 of 6 labelled existence-only tests. The miss is truthiness of a
call (`assert parse(x)`), excluded because `assert is_valid(x)` is a real check.

Negatives: 12 hits (5.5 per 1k), 11 `isinstance` and 1 `hasattr`. All
sampled hits test the type or attribute on purpose (`test_returns_Attr`,
`test_json_encodes_as_bytes`). It does not meet the WARNING bar, so it ships
as INFO, hidden by default. `re.*(...) is not None` is exempt: it checks a match.

### `vacuity` on real suites

| Suite | Tests | Findings | Plain | `--review` (performance only) | `--review` (vacuity only) |
|---|---|---|---|---|---|
| this project | 372 | 0 | 3.04 s | 3.12 s | 3.18 s |
| attrs (59 `@given` functions) | 1,407 | 0 | 3.84 s | 4.49 s | 4.71 s |

Means of 3 runs, Python 3.13. attrs ran with `tests/test_packaging.py`
deselected: 3 of its tests fail without the plugin, because a shallow
checkout without tags gets a `dev1` version.

The first attrs run reported 44 false positives. Every one inspected (about 15) was a `@given` test, and the fix brought the count to 0. The
Hypothesis wrapper copies the test's file, name and first line, so `vacuity`
watched the wrapper instead of the body. Fixed; design note updated.

click was not run: running it was not permitted in the session.

### `smells.vacuous_loop`: INFO when `vacuity` runs

26 hits (11.8 per 1k): loops over collections that are non-empty by
construction (`fields(C)`, `r.history`). No sampled loop was actually empty.
When `vacuity` runs it reports the loops that were, so the static guess drops
to INFO. It stays WARNING on Python < 3.12 or with `vacuity` excluded.

### Open: rules that fire on healthy code by design

| Rule | Hits | Per 1k | Notes |
|---|---|---|---|
| `patterns.slow_call` | 137 | 62.4 | 123 in requests and 14 in httpx: each suite calls its own library (`requests.get`, `httpx.get`). The library under test is the "network" call. |
| `assertions.missing` | 66 | 30.0 | 46 in attrs, mostly "nothing happens if types match" tests: the check is that the call does not raise. |
