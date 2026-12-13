"""Analyzer for assertion quality in tests."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from pytest_review.analyzers.base import (
    AnalyzerResult,
    Issue,
    Severity,
    StaticAnalyzer,
    TestItemInfo,
)

if TYPE_CHECKING:
    from pytest_review.config import ReviewConfig


def _dotted_name(node: ast.expr) -> str:
    """Return ``a.b.c`` for an attribute chain, or "" when it is not one."""
    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return ""
    parts.append(current.id)
    return ".".join(reversed(parts))


def _patched_targets(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Dotted targets this test patches, from decorators and ``with`` items."""
    targets: set[str] = set()

    def _record(call: ast.Call) -> None:
        name = _dotted_name(call.func)
        if not (name == "patch" or name.endswith(".patch")):
            return
        if call.args and isinstance(call.args[0], ast.Constant):
            value = call.args[0].value
            if isinstance(value, str):
                targets.add(value)

    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call):
            _record(decorator)
    for child in ast.walk(node):
        if isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                if isinstance(item.context_expr, ast.Call):
                    _record(item.context_expr)
    return targets


# Constructors whose instances return whatever the test configured.
_MOCK_FACTORIES = frozenset(
    {
        "Mock",
        "MagicMock",
        "AsyncMock",
        "NonCallableMock",
        "NonCallableMagicMock",
        "PropertyMock",
        "create_autospec",
    }
)


def _local_mock_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Names every assignment of which, in this test, builds a mock.

    A mock built with ``wraps=`` forwards to a real object, so it is excluded.
    """
    mocks: set[str] = set()
    other: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Assign):
            continue
        value = child.value
        is_mock = (
            isinstance(value, ast.Call)
            and _dotted_name(value.func).rsplit(".", 1)[-1] in _MOCK_FACTORIES
            and not any(kw.arg == "wraps" for kw in value.keywords)
        )
        for target in child.targets:
            if isinstance(target, ast.Name):
                (mocks if is_mock else other).add(target.id)
    return mocks - other


def _root_name(node: ast.expr) -> str:
    """Return the base name of an attribute/call/subscript chain, or ""."""
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""


def _mock_tautology(assert_node: ast.Assert, mocks: set[str]) -> str:
    """Describe how *assert_node* reads back a local mock's configured value, or ""."""
    for sub in ast.walk(assert_node.test):
        if isinstance(sub, ast.Call):
            root = _root_name(sub.func)
            attr = sub.func.attr if isinstance(sub.func, ast.Attribute) else ""
            if (
                root in mocks
                and not attr.startswith("assert")
                and attr not in AssertionVisitor._FAKE_MOCK_ASSERTIONS
            ):
                return f"calls the local mock '{root}'"
        elif (
            isinstance(sub, ast.Attribute)
            and sub.attr in ("return_value", "side_effect")
            and _root_name(sub) in mocks
        ):
            return f"reads '{sub.attr}' of the local mock '{_root_name(sub)}'"
    return ""


def _existence_check(test: ast.expr) -> str:
    """Name the existence-only check *test* performs, or "" if it checks a value."""
    if isinstance(test, ast.Name):
        return "truthiness"
    if isinstance(test, ast.Call) and isinstance(test.func, ast.Name):
        return test.func.id if test.func.id in ("isinstance", "hasattr", "callable") else ""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1):
        return ""
    op, left, right = test.ops[0], test.left, test.comparators[0]
    if not isinstance(right, ast.Constant):
        return ""
    if isinstance(op, ast.IsNot) and right.value is None:
        # ``re.search(...) is not None`` checks that a pattern matched.
        called = _dotted_name(left.func) if isinstance(left, ast.Call) else ""
        return "" if called.startswith("re.") else "is not None"
    is_len = (
        isinstance(left, ast.Call) and isinstance(left.func, ast.Name) and left.func.id == "len"
    )
    nonempty = (isinstance(op, (ast.Gt, ast.NotEq)) and right.value == 0) or (
        isinstance(op, ast.GtE) and right.value == 1
    )
    return "len > 0" if is_len and nonempty else ""


class AssertionVisitor(ast.NodeVisitor):
    """AST visitor that collects assertion information."""

    # Mock assertion methods that are silently truthy when referenced, not called
    _MOCK_ASSERTIONS = frozenset(
        {"called", "call_count", "called_once", "called_with", "called_once_with"}
    )

    # pytest helpers that act as assertions (qualified or bare). ``approx`` is
    # absent: it verifies nothing outside an ``assert``, which is counted itself.
    _PYTEST_HELPERS = frozenset({"raises", "warns"})

    # pytester's LineMatcher methods, which raise on mismatch.
    _LINE_MATCHERS = frozenset(
        {"fnmatch_lines", "re_match_lines", "no_fnmatch_line", "no_re_match_line"}
    )

    # Names that look like Mock assertions but are not Mock methods. Before
    # Python 3.12 Mock auto-creates them, so the call returns a truthy Mock.
    _FAKE_MOCK_ASSERTIONS = frozenset(
        {"called_with", "called_once_with", "called_once", "has_calls", "any_call", "not_called"}
    )

    def __init__(self, root: ast.FunctionDef | ast.AsyncFunctionDef | None = None) -> None:
        self._root = root
        self.nested_defs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self.loaded_names: set[str] = set()
        self.fake_mock_assertions: list[tuple[ast.Call, str]] = []
        self.assertions: list[ast.Assert] = []
        self.pytest_assertions: list[ast.Call] = []
        self.helper_assertions: list[ast.Call] = []
        self.trivial_assertions: list[tuple[ast.Assert, str]] = []
        self.always_true: list[tuple[ast.Assert, str]] = []
        self.uncalled_assertions: list[tuple[ast.Assert, str]] = []

    def visit_Assert(self, node: ast.Assert) -> None:
        self.assertions.append(node)
        self._check_trivial(node)
        self._check_always_true(node)
        self._check_uncalled_assertion(node)
        self.generic_visit(node)

    def _check_always_true(self, node: ast.Assert) -> None:
        """Assertions on objects that are truthy regardless of the data.

        ``assert (x > 0 for x in items)`` asserts on the *generator object*,
        which is always truthy, so the comparison inside it never runs. Same for
        a lambda: the function object is asserted, never the call.
        """
        test = node.test
        if isinstance(test, ast.GeneratorExp):
            self.always_true.append((node, "a generator expression, which is always truthy"))
        elif isinstance(test, ast.Lambda):
            self.always_true.append((node, "a lambda, which is always truthy"))

    def _check_uncalled_assertion(self, node: ast.Assert) -> None:
        """``assert mock.assert_called_once`` -- the method is never called.

        Referencing a bound method is always truthy, so the assertion passes no
        matter what the mock did. Ruff's PGH005 catches the bare-statement form
        (``mock.assert_called_once``) but not this one, where it hides inside an
        ``assert``.
        """
        test = node.test
        if isinstance(test, ast.Attribute) and (
            test.attr.startswith("assert_") or test.attr in self._MOCK_ASSERTIONS
        ):
            self.uncalled_assertions.append((node, test.attr))

    def _visit_def(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        # Nested helpers are deferred: their assertions run only if they are used.
        if self._root is not None and node is not self._root:
            self.nested_defs.append(node)
            return
        self.generic_visit(node)

    visit_FunctionDef = _visit_def
    visit_AsyncFunctionDef = _visit_def

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.loaded_names.add(node.id)

    def visit_nested_used(self) -> list[str]:
        """Visit nested helpers the test references; return names of unused ones."""
        pending = self.nested_defs
        self.nested_defs = []
        progress = True
        while progress:
            progress = False
            for helper in list(pending):
                if helper.name in self.loaded_names:
                    pending.remove(helper)
                    self.generic_visit(helper)
                    progress = True
            pending.extend(self.nested_defs)
            self.nested_defs = []
        return [
            helper.name
            for helper in pending
            if any(isinstance(n, ast.Assert) for n in ast.walk(helper))
        ]

    def visit_Call(self, node: ast.Call) -> None:
        call_name = self._get_call_name(node.func)
        if isinstance(node.func, ast.Attribute) and call_name in self._FAKE_MOCK_ASSERTIONS:
            self.fake_mock_assertions.append((node, call_name))

        if call_name in self._PYTEST_HELPERS:
            self.pytest_assertions.append(node)
        elif isinstance(node.func, ast.Attribute) and call_name in self._LINE_MATCHERS:
            self.helper_assertions.append(node)
        elif self._is_assertion_helper_name(call_name):
            # Mock assertions (mock.assert_called_once, assert_called_with),
            # unittest-style assertions (self.assertEqual, self.assertTrue),
            # and user-defined helpers (assert_rss_bounded, assert_valid_response).
            self.helper_assertions.append(node)

        self.generic_visit(node)

    @staticmethod
    def _get_call_name(func: ast.expr) -> str:
        """Return the final name of a call target (e.g. ``foo`` for ``a.b.foo``)."""
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return ""

    @staticmethod
    def _is_assertion_helper_name(name: str) -> bool:
        """Return True for names that conventionally denote an assertion helper.

        Covers three families:
        - ``assert_*`` snake_case helpers (mock ``assert_called_once``,
          user-defined ``assert_rss_bounded``).
        - unittest-style camelCase helpers (``assertEqual``, ``assertTrue``,
          ``assertRaises``, ``assertIn``, ...).
        - the bare ``assert_`` name itself.
        """
        if not name or not name.startswith("assert"):
            return False
        if name == "assert_" or name.startswith("assert_"):
            return True
        prefix_len = len("assert")
        # assertEqual, assertTrue, assertRaises, ... (next char is uppercase)
        return len(name) > prefix_len and name[prefix_len].isupper()

    def _check_trivial(self, node: ast.Assert) -> None:
        """Record assertions whose outcome does not depend on the code under test."""
        test = node.test

        if isinstance(test, ast.Constant):
            if test.value is True or test.value is False:
                self.trivial_assertions.append((node, f"assert {test.value}"))
            elif test.value:
                reason = f"assert {test.value!r} (always truthy)"
                self.trivial_assertions.append((node, reason))
            return

        if not (isinstance(test, ast.Compare) and len(test.ops) == 1):
            return
        left, right = test.left, test.comparators[0]
        # Two calls build two values, so ``C(1) == C(1)`` exercises __eq__.
        if ast.dump(left) != ast.dump(right) or any(
            isinstance(n, ast.Call) for n in ast.walk(left)
        ):
            return
        if isinstance(test.ops[0], (ast.Eq, ast.Is)):
            self.trivial_assertions.append((node, "comparing value to itself"))

    @property
    def total_assertions(self) -> int:
        return len(self.assertions) + len(self.pytest_assertions) + len(self.helper_assertions)


class AssertionsAnalyzer(StaticAnalyzer):
    """Analyzes assertion quality in tests."""

    name = "assertions"
    description = "Checks for missing, trivial, or weak assertions"

    def __init__(self, config: ReviewConfig) -> None:
        super().__init__(config)
        typed = config.get_assertions_config()
        self._min_assertions = typed.min_assertions

    def _analyze_ast(self, test: TestItemInfo, result: AnalyzerResult) -> None:
        visitor = AssertionVisitor(root=test.node)
        visitor.visit(test.node)
        unused_helpers = visitor.visit_nested_used()

        # Check for empty tests (no assertions)
        if visitor.total_assertions == 0:
            message = "Test has no assertions"
            if unused_helpers:
                names = ", ".join(f"'{name}'" for name in unused_helpers)
                message += f"; the assertions in nested {names} never run: it is never used"
            result.add_issue(
                Issue(
                    rule="assertions.missing",
                    message=message,
                    severity=Severity.ERROR,
                    file_path=test.file_path,
                    line=test.line,
                    test_name=test.name,
                    suggestion="Add at least one assertion to verify expected behavior",
                )
            )

        # Check for too few assertions
        elif visitor.total_assertions < self._min_assertions:
            result.add_issue(
                Issue(
                    rule="assertions.insufficient",
                    message=f"Test has only {visitor.total_assertions} assertion(s), "
                    f"minimum is {self._min_assertions}",
                    severity=Severity.WARNING,
                    file_path=test.file_path,
                    line=test.line,
                    test_name=test.name,
                )
            )

        # Check for trivial assertions
        for assert_node, reason in visitor.trivial_assertions:
            result.add_issue(
                Issue(
                    rule="assertions.trivial",
                    message=f"Trivial assertion: {reason}",
                    severity=Severity.ERROR,
                    file_path=test.file_path,
                    line=assert_node.lineno,
                    test_name=test.name,
                    suggestion="Replace with a meaningful assertion that tests actual behavior",
                )
            )

        for assert_node, what in visitor.always_true:
            result.add_issue(
                Issue(
                    rule="assertions.always_true",
                    message=f"Assertion is on {what}; it cannot fail",
                    severity=Severity.ERROR,
                    file_path=test.file_path,
                    line=assert_node.lineno,
                    test_name=test.name,
                    suggestion="Wrap in all()/any(), or assert the materialised list",
                )
            )

        for assert_node, attr in visitor.uncalled_assertions:
            result.add_issue(
                Issue(
                    rule="assertions.uncalled_assertion",
                    message=(
                        f"'{attr}' is referenced but never called, so the assertion is always true"
                    ),
                    severity=Severity.ERROR,
                    file_path=test.file_path,
                    line=assert_node.lineno,
                    test_name=test.name,
                    suggestion=f"Call it: {attr}(...)",
                )
            )

        for call, name in visitor.fake_mock_assertions:
            result.add_issue(
                Issue(
                    rule="assertions.fake_mock_assertion",
                    message=(
                        f"'{name}' is not a Mock method; Mock creates it on access, "
                        f"so the call checks nothing"
                    ),
                    severity=Severity.ERROR,
                    file_path=test.file_path,
                    line=call.lineno,
                    test_name=test.name,
                    suggestion=f"Use assert_{name}(...)",
                )
            )

        mocks = _local_mock_names(test.node)
        for assert_node in visitor.assertions if mocks else []:
            how = _mock_tautology(assert_node, mocks)
            if how:
                result.add_issue(
                    Issue(
                        rule="assertions.mock_tautology",
                        message=(
                            f"Assertion {how}; it verifies the value the test configured, "
                            f"not the code under test"
                        ),
                        severity=Severity.ERROR,
                        file_path=test.file_path,
                        line=assert_node.lineno,
                        test_name=test.name,
                        suggestion="Pass the mock to the code under test and assert on its output",
                    )
                )

        # A test that asserts on a direct call to something it patched is
        # verifying unittest.mock, not the code under test: the patched object's
        # behaviour is entirely defined by the test itself.
        patched = _patched_targets(test.node)
        if patched:
            for assert_node in visitor.assertions:
                for call in (n for n in ast.walk(assert_node) if isinstance(n, ast.Call)):
                    called = _dotted_name(call.func)
                    if not called:
                        continue
                    if any(called == target or target.endswith(f".{called}") for target in patched):
                        result.add_issue(
                            Issue(
                                rule="assertions.mock_tautology",
                                message=(
                                    f"Assertion calls '{called}', which this test patched; "
                                    f"it verifies the mock, not the code under test"
                                ),
                                severity=Severity.ERROR,
                                file_path=test.file_path,
                                line=assert_node.lineno,
                                test_name=test.name,
                                suggestion=(
                                    "Assert on the code that *uses* the patched dependency"
                                ),
                            )
                        )
                        break

        # Every check is about existence or type, not value: the test passes for
        # almost any implementation. INFO, because healthy suites do this when
        # the type is the behaviour under test (docs/dev/measurement.md).
        checks = [_existence_check(a.test) for a in visitor.assertions]
        if (
            checks
            and all(checks)
            and not visitor.pytest_assertions
            and not visitor.helper_assertions
        ):
            result.add_issue(
                Issue(
                    rule="assertions.existence_only",
                    message=(
                        f"Every assertion checks only existence or type "
                        f"({', '.join(sorted(set(checks)))}), not a value"
                    ),
                    severity=Severity.INFO,
                    file_path=test.file_path,
                    line=test.line,
                    test_name=test.name,
                    suggestion="Assert the expected value as well",
                )
            )

        # Check assertion-to-logic ratio. A test whose body is almost all setup
        # and almost no verification is a defect signal, not a style opinion:
        # it is doing work nobody checks.
        statement_count = sum(1 for node in ast.walk(test.node) if isinstance(node, ast.stmt))
        total = visitor.total_assertions
        if statement_count >= 10 and total > 0 and total / statement_count < 0.1:
            result.add_issue(
                Issue(
                    rule="assertions.low_ratio",
                    message=(
                        f"Low assertion-to-logic ratio: {total} assertion(s) "
                        f"across {statement_count} statements"
                    ),
                    severity=Severity.INFO,
                    file_path=test.file_path,
                    line=test.line,
                    test_name=test.name,
                    suggestion="Test has too much setup/logic relative to what it verifies",
                )
            )

        # Store metadata
        result.metadata["assertion_count"] = visitor.total_assertions
        result.metadata["trivial_count"] = len(visitor.trivial_assertions)
