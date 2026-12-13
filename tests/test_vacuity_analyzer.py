"""Tests for the vacuity analyzer: passing tests whose assertions never ran."""

from __future__ import annotations

import ast
import contextlib
import sys

import pytest

from pytest_review.analyzers.vacuity import assert_lines

needs_monitoring = pytest.mark.skipif(
    sys.version_info < (3, 12), reason="sys.monitoring requires Python 3.12+"
)

RULE = "vacuity.no_assertion_ran"


def _flagged(pytester: pytest.Pytester, source: str) -> list[str]:
    """Names of tests reported by the rule."""
    pytester.makepyfile(test_mod=source)
    result = pytester.runpytest("--review", "--review-only=vacuity", "-p", "no:cacheprovider")
    return [
        line.split(f"{RULE} [", 1)[1].split("] ", 1)[0]
        for line in result.outlines
        if f"{RULE} [" in line
    ]


@needs_monitoring
class TestRuntime:
    def test_empty_parametrized_case_is_reported(self, pytester: pytest.Pytester) -> None:
        source = """
            import pytest

            @pytest.mark.parametrize("items", [[1, 2], []], ids=["full", "empty"])
            def test_all_positive(items):
                for item in items:
                    assert item > 0
        """
        assert _flagged(pytester, source) == ["test_all_positive[empty]"]

    def test_untaken_branch_is_reported(self, pytester: pytest.Pytester) -> None:
        source = """
            def test_branch():
                value = 1
                if value > 5:
                    assert value == 6
        """
        assert _flagged(pytester, source) == ["test_branch"]

    def test_early_return_is_reported(self, pytester: pytest.Pytester) -> None:
        source = """
            def test_returns():
                return
                assert 1 + 1 == 2
        """
        assert _flagged(pytester, source) == ["test_returns"]

    def test_multiline_assert_counts(self, pytester: pytest.Pytester) -> None:
        source = """
            def test_multiline():
                assert (
                    1 + 1
                    == 2
                )
        """
        assert _flagged(pytester, source) == []

    def test_failing_test_is_not_reported(self, pytester: pytest.Pytester) -> None:
        source = """
            def test_fails():
                raise ValueError
                assert 1 + 1 == 2
        """
        assert _flagged(pytester, source) == []

    def test_method_and_patch_decorator(self, pytester: pytest.Pytester) -> None:
        source = """
            import os
            from unittest import mock

            class TestThing:
                @mock.patch("os.getcwd")
                def test_patched(self, getcwd):
                    for x in []:
                        assert x
        """
        assert _flagged(pytester, source) == ["test_patched"]

    def test_inline_suppression(self, pytester: pytest.Pytester) -> None:
        source = """
            # review: ignore[vacuity.no_assertion_ran]
            def test_branch():
                if False:
                    assert 1 + 1 == 2
        """
        assert _flagged(pytester, source) == []

    _IMPERSONATE = """
        import types

        def impersonate(func, expose_inner):
            # Like Hypothesis's @given: a generated wrapper that copies the
            # test's code location but runs the body elsewhere.
            def wrapper():
                return func()

            code = func.__code__
            wrapper.__code__ = wrapper.__code__.replace(
                co_filename=code.co_filename,
                co_name=code.co_name,
                co_firstlineno=code.co_firstlineno,
            )
            if expose_inner:
                wrapper.hypothesis = types.SimpleNamespace(inner_test=func)
            return wrapper
    """

    def test_wrapper_impersonating_test_is_not_reported(self, pytester: pytest.Pytester) -> None:
        source = (
            self._IMPERSONATE
            + """
        @lambda f: impersonate(f, expose_inner=False)
        def test_runs_assert():
            assert 1 + 1 == 2
        """
        )
        assert _flagged(pytester, source) == []

    def test_hypothesis_inner_test_is_observed(self, pytester: pytest.Pytester) -> None:
        source = (
            self._IMPERSONATE
            + """
        @lambda f: impersonate(f, expose_inner=True)
        def test_runs_assert():
            assert 1 + 1 == 2

        @lambda f: impersonate(f, expose_inner=True)
        def test_empty_loop():
            for x in []:
                assert x
        """
        )
        assert _flagged(pytester, source) == ["test_empty_loop"]

    def test_no_free_tool_id_skips_check(self, pytester: pytest.Pytester) -> None:
        source = """
            def test_branch():
                if False:
                    assert 1 + 1 == 2
        """
        claimed = []
        for tool in (3, 4):
            # An id may already be held, e.g. by an outer ``--review`` run.
            with contextlib.suppress(ValueError):
                sys.monitoring.use_tool_id(tool, "occupant")
                claimed.append(tool)
        try:
            flagged = _flagged(pytester, source)
        finally:
            for tool in claimed:
                sys.monitoring.free_tool_id(tool)
        assert flagged == []


class TestEligibility:
    @staticmethod
    def _lines(source: str) -> frozenset[int]:
        node = ast.parse(source).body[0]
        assert isinstance(node, ast.FunctionDef)
        return assert_lines(node)

    def test_own_asserts(self) -> None:
        source = "def test_x():\n    x = 1\n    assert (\n        x\n    )\n"
        assert self._lines(source) == {3, 4, 5}

    @pytest.mark.parametrize(
        "body",
        [
            "with pytest.raises(ValueError):\n        f()\n    assert True",
            "m.assert_called_once()\n    assert True",
            "def check():\n        assert True\n    check()\n    assert True",
            "f()",
        ],
    )
    def test_other_verification_routes_are_ineligible(self, body: str) -> None:
        assert self._lines(f"def test_x():\n    {body}\n") == frozenset()


@pytest.mark.skipif(sys.version_info >= (3, 12), reason="checks the pre-3.12 no-op")
def test_older_python_records_nothing(pytester: pytest.Pytester) -> None:
    source = """
        def test_branch():
            if False:
                assert 1 + 1 == 2
    """
    assert _flagged(pytester, source) == []
