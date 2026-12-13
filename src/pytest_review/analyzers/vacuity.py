"""Runtime detection of passing tests whose assertions never executed.

Design notes: ``docs/dev/runtime-assertions.md``. Requires Python 3.12+
(``sys.monitoring``); on older versions the analyzer records nothing.
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import sys
from collections.abc import Generator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pytest_review.analyzers.assertions import AssertionVisitor
from pytest_review.analyzers.base import (
    AnalyzerResult,
    DynamicAnalyzer,
    Issue,
    Severity,
    parse_suppressed_rules,
    suppression_scope,
)

if TYPE_CHECKING:
    from types import CodeType

    import pytest

    from pytest_review.config import ReviewConfig

_RULE = "vacuity.no_assertion_ran"
_monitoring: Any = getattr(sys, "monitoring", None)
AVAILABLE = _monitoring is not None
# Ids CPython does not reserve. 4 first: Hypothesis's failure explainer and
# coverage.py's metacov mode use 3.
_TOOL_IDS = (4, 3)


def assert_lines(node: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[int]:
    """Lines of the test's own ``assert`` statements, or empty if the check does not apply.

    Empty when the test verifies anything through another route (``pytest.raises``,
    ``assert_*`` helpers, nested helpers), since that would not hit these lines.
    """
    visitor = AssertionVisitor(root=node)
    visitor.visit(node)
    own = list(visitor.assertions)
    visitor.visit_nested_used()
    if (
        not own
        or visitor.pytest_assertions
        or visitor.helper_assertions
        or len(visitor.assertions) != len(own)
    ):
        return frozenset()
    return frozenset(line for a in own for line in range(a.lineno, (a.end_lineno or a.lineno) + 1))


class _Target:
    """What the analyzer needs to know about one test function."""

    def __init__(self, code: CodeType, lines: frozenset[int], path: Path, line: int) -> None:
        self.code = code
        self.lines = lines
        self.path = path
        self.line = line


class VacuityAnalyzer(DynamicAnalyzer):
    """Reports passing tests in which none of their ``assert`` statements ran."""

    name = "vacuity"
    description = "Detects passing tests whose assertions never executed"
    category = "assertions"

    def __init__(self, config: ReviewConfig) -> None:
        super().__init__(config)
        self._targets: dict[CodeType, _Target | None] = {}
        self._trees: dict[str, tuple[str, ast.Module] | None] = {}
        self._observed: dict[str, tuple[_Target, str, bool]] = {}
        self._results: list[AnalyzerResult] = []

    def _tree(self, filename: str) -> tuple[str, ast.Module] | None:
        if filename not in self._trees:
            try:
                source = Path(filename).read_text()
                self._trees[filename] = (source, ast.parse(source))
            except (OSError, SyntaxError, ValueError):
                self._trees[filename] = None
        return self._trees[filename]

    def _target(self, code: CodeType) -> _Target | None:
        if code in self._targets:
            return self._targets[code]
        target: _Target | None = None
        parsed = self._tree(code.co_filename)
        if parsed is not None:
            source, tree = parsed
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                first = min([node.lineno] + [d.lineno for d in node.decorator_list])
                if node.name != code.co_name or first != code.co_firstlineno:
                    continue
                suppressed = _RULE in parse_suppressed_rules(suppression_scope(source, node))
                lines = assert_lines(node)
                # A generated wrapper can copy the test's location without holding
                # its body; its qualname still shows where it was defined.
                genuine = "<locals>" not in getattr(code, "co_qualname", "")
                if lines and genuine and not suppressed:
                    target = _Target(code, lines, Path(code.co_filename), node.lineno)
                break
        self._targets[code] = target
        return target

    @contextlib.contextmanager
    def observe_call(self, item: pytest.Function) -> Generator[None, None, None]:
        """Record whether any of the test's assert lines ran during its call."""
        func = inspect.unwrap(getattr(item.obj, "__func__", item.obj))
        # Hypothesis's @given wrapper copies the test's code location but runs
        # the body in ``inner_test``.
        inner = getattr(getattr(func, "hypothesis", None), "inner_test", None)
        if inner is not None:
            func = inspect.unwrap(inner)
        code = getattr(func, "__code__", None)
        target = self._target(code) if code is not None and _monitoring else None
        tool = self._acquire_tool() if target is not None else None
        if target is None or tool is None:
            yield
            return

        ran = False
        lines = target.lines

        def on_line(code: CodeType, line: int) -> None:
            nonlocal ran
            if line in lines:
                ran = True
                # The answer is known; stop paying for events in this call.
                _monitoring.set_local_events(tool, code, 0)

        events = _monitoring.events
        _monitoring.register_callback(tool, events.LINE, on_line)
        _monitoring.set_local_events(tool, target.code, events.LINE)
        try:
            yield
        finally:
            _monitoring.set_local_events(tool, target.code, 0)
            _monitoring.register_callback(tool, events.LINE, None)
            _monitoring.free_tool_id(tool)
            self._observed[item.nodeid] = (target, item.name, ran)

    @staticmethod
    def _acquire_tool() -> int | None:
        for tool in _TOOL_IDS:
            try:
                _monitoring.use_tool_id(tool, "pytest-review")
            except ValueError:
                continue
            return tool
        return None

    def on_test_start(self, test_id: str) -> None:
        """No-op: observation is bracketed around the test call itself."""

    def on_test_end(self, test_id: str, passed: bool, duration: float) -> None:
        observed = self._observed.pop(test_id, None)
        if observed is None or not passed:
            return
        target, test_name, ran = observed
        if ran:
            return
        result = AnalyzerResult(analyzer_name=self.name)
        result.add_issue(
            Issue(
                rule=_RULE,
                message="Test passed, but none of its assert statements ran",
                severity=Severity.WARNING,
                file_path=target.path,
                line=target.line,
                test_name=test_name,
                suggestion=(
                    "Check for an empty loop, an untaken branch or an early return; "
                    "assert the precondition first"
                ),
            )
        )
        self._results.append(result)

    def get_results(self) -> list[AnalyzerResult]:
        return self._results
