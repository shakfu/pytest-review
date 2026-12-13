# Runtime assertion check (`vacuity` analyzer)

Rule: `vacuity.no_assertion_ran` (WARNING). A test passed, its body contains
`assert` statements, and none of them executed.

## Why runtime

Static rules (`smells.vacuous_loop`, `smells.early_return`) report tests that
*could* skip their assertions. Only execution shows that they *did*: an empty
loop, an untaken `if`, an early `return`, or a parametrized case that takes a
different path.

## Mechanism

- `pytest_pyfunc_call` brackets the call of the test function only, so fixture
  setup and teardown are excluded.
- `sys.monitoring` LINE events are enabled locally on the test function's code
  object. A hit on any line of an `assert` statement counts as executed.
- The observed function is the test after `inspect.unwrap`. For Hypothesis's
  `@given` it is `wrapper.hypothesis.inner_test`: the wrapper copies the test's
  file, name and first line but not its body. Any other code object whose
  `co_qualname` contains `<locals>` is a generated wrapper and is not observed.
- Once an assert line runs, the callback turns off events for that code object
  for the rest of the call. Hypothesis repeats the body up to 100 times.
- The tool id is the first free one of 4 and 3. Hypothesis's failure explainer
  and coverage.py's metacov mode use 3. If neither is free, the check is skipped.

## Eligibility

The check runs only when every verification in the test is an `assert`
statement in the test function's own body. It is skipped when the test also
uses `pytest.raises`/`warns`, `assert_*`/`assertX` helpers, or nested helpers
containing asserts. Those verify through other code objects, so a missing line
hit would be a false positive.

A module-level helper that asserts internally is not detected statically. If
the test's own asserts are all skipped while such a helper verifies, the rule
fires. Suppress it with `# review: ignore[vacuity.no_assertion_ran]`.

## Alternatives rejected

- `pytest_assertion_pass` hook: needs the `enable_assertion_pass_hook` ini
  option, read at rewrite time, and stale `.pyc` files must be cleared when it
  changes. A plugin cannot enable it reliably.
- `sys.settrace` for Python < 3.12: one global tracer, which conflicts with
  coverage.py and debuggers. 3.9 and 3.10 are end-of-life, so it would only
  serve 3.11. The analyzer does nothing on Python < 3.12.
