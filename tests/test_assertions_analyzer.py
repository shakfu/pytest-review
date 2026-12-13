"""Tests for the assertions analyzer."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from pytest_review.analyzers.assertions import AssertionsAnalyzer
from pytest_review.analyzers.base import Severity, TestItemInfo
from pytest_review.config import ReviewConfig


def make_test_info(source: str, name: str = "test_example") -> TestItemInfo:
    """Helper to create TestItemInfo from source code."""
    tree = ast.parse(source)
    func_node = tree.body[0]
    assert isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef))
    return TestItemInfo(
        name=name,
        file_path=Path("test_file.py"),
        line=1,
        node=func_node,
        source=source,
    )


class TestAssertionsAnalyzer:
    def test_detects_empty_test(self) -> None:
        source = """
def test_empty():
    pass
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_empty")

        result = analyzer.analyze(test_info)

        assert result.issue_count == 1
        assert result.issues[0].rule == "assertions.missing"
        assert result.issues[0].severity == Severity.ERROR

    def test_detects_assert_true(self) -> None:
        source = """
def test_trivial():
    assert True
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_trivial")

        result = analyzer.analyze(test_info)

        # Should have trivial assertion issue
        trivial_issues = [i for i in result.issues if i.rule == "assertions.trivial"]
        assert len(trivial_issues) == 1
        assert "assert True" in trivial_issues[0].message

    def test_detects_assert_false(self) -> None:
        source = """
def test_always_fails():
    assert False
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_always_fails")

        result = analyzer.analyze(test_info)

        trivial_issues = [i for i in result.issues if i.rule == "assertions.trivial"]
        assert len(trivial_issues) == 1
        assert "assert False" in trivial_issues[0].message

    def test_detects_tautology(self) -> None:
        source = """
def test_tautology():
    x = 5
    assert x == x
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_tautology")

        result = analyzer.analyze(test_info)

        trivial_issues = [i for i in result.issues if i.rule == "assertions.trivial"]
        assert len(trivial_issues) == 1
        assert "comparing value to itself" in trivial_issues[0].message

    def test_accepts_valid_assertion(self) -> None:
        source = """
def test_valid():
    result = 1 + 1
    assert result == 2
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_valid")

        result = analyzer.analyze(test_info)

        assert result.issue_count == 0

    def test_counts_pytest_raises(self) -> None:
        source = """
def test_raises():
    import pytest
    with pytest.raises(ValueError):
        raise ValueError("test")
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_raises")

        result = analyzer.analyze(test_info)

        # pytest.raises counts as an assertion
        assert result.metadata["assertion_count"] == 1
        missing_issues = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing_issues) == 0

    def test_respects_min_assertions_config(self) -> None:
        source = """
def test_one_assertion():
    assert True is True
"""
        config = ReviewConfig.from_dict(
            {"analyzers": {"assertions": {"enabled": True, "min_assertions": 2}}}
        )
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_one_assertion")

        result = analyzer.analyze(test_info)

        insufficient_issues = [i for i in result.issues if i.rule == "assertions.insufficient"]
        assert len(insufficient_issues) == 1

    def _raises_issues(self, source: str, name: str) -> list[str]:
        analyzer = AssertionsAnalyzer(ReviewConfig())
        result = analyzer.analyze(make_test_info(source.strip(), name))
        return [i.rule for i in result.issues if i.rule == "assertions.raises_without_match"]

    def test_no_raises_issue_with_excinfo_match(self) -> None:
        """``excinfo.match(...)`` after ``as excinfo`` verifies the message."""
        source = """
def test_raises_excinfo_match():
    import pytest
    with pytest.raises(ValueError) as excinfo:
        do_something()
    excinfo.match("invalid")
"""
        assert self._raises_issues(source, "test_raises_excinfo_match") == []

    def test_no_raises_issue_with_str_excinfo_value(self) -> None:
        """``assert ... in str(excinfo.value)`` verifies the message."""
        source = """
def test_raises_str_value():
    import pytest
    with pytest.raises(ValueError) as excinfo:
        do_something()
    assert "invalid" in str(excinfo.value)
"""
        assert self._raises_issues(source, "test_raises_str_value") == []

    def test_detects_mock_assert_called_once(self) -> None:
        source = """
def test_mock_assert():
    mock_obj = create_mock()
    do_work(mock_obj)
    mock_obj.assert_called_once()
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_mock_assert")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_mock_assert_called_with(self) -> None:
        source = """
def test_mock_call_with():
    mock_obj = create_mock()
    do_work(mock_obj, 42)
    mock_obj.assert_called_with(42)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_mock_call_with")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_mock_assert_any_call(self) -> None:
        source = """
def test_mock_any_call():
    mock_obj = create_mock()
    do_work(mock_obj)
    mock_obj.assert_any_call(1, 2)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_mock_any_call")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_mock_assert_not_called(self) -> None:
        source = """
def test_mock_not_called():
    mock_obj = create_mock()
    skip_work(mock_obj)
    mock_obj.assert_not_called()
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_mock_not_called")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_mock_assert_has_calls(self) -> None:
        source = """
def test_mock_has_calls():
    mock_obj = create_mock()
    do_work(mock_obj)
    mock_obj.assert_has_calls([call(1), call(2)])
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_mock_has_calls")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_user_defined_assert_helper(self) -> None:
        source = """
def test_helper():
    result = run_query()
    assert_rss_bounded(result, max_mb=100)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_helper")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_unittest_style_assert_equal(self) -> None:
        source = """
def test_unittest():
    self.assertEqual(compute(), 42)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_unittest")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_unittest_style_assert_true(self) -> None:
        source = """
def test_unittest_true():
    self.assertTrue(compute())
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_unittest_true")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_detects_bare_raises_context_manager(self) -> None:
        source = """
def test_bare_raises():
    from pytest import raises
    with raises(ValueError):
        do_something()
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_bare_raises")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 0
        assert result.metadata["assertion_count"] == 1

    def test_non_assertion_helper_not_counted(self) -> None:
        source = """
def test_non_helper():
    result = compute_value()
    process(result)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_non_helper")

        result = analyzer.analyze(test_info)

        # No assert-prefixed calls -- should be flagged as missing.
        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 1

    def test_similar_but_non_assert_name_not_counted(self) -> None:
        # ``asserted`` starts with ``assert`` but is not an assertion helper.
        source = """
def test_not_assert():
    asserted(42)
    assertion(x)
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_not_assert")

        result = analyzer.analyze(test_info)

        missing = [i for i in result.issues if i.rule == "assertions.missing"]
        assert len(missing) == 1

    def _rules(self, source: str, name: str) -> list[str]:
        analyzer = AssertionsAnalyzer(ReviewConfig())
        return [i.rule for i in analyzer.analyze(make_test_info(source.strip(), name)).issues]

    def test_detects_generator_expression_in_assert(self) -> None:
        """``assert (x for x in xs)`` asserts on the generator object, not the values."""
        source = """
def test_all_positive(items):
    assert (x > 0 for x in items)
"""
        assert "assertions.always_true" in self._rules(source, "test_all_positive")

    def test_detects_lambda_in_assert(self) -> None:
        source = """
def test_predicate():
    assert lambda: False
"""
        assert "assertions.always_true" in self._rules(source, "test_predicate")

    def test_list_comprehension_in_assert_is_fine(self) -> None:
        """A comprehension is materialised, so its truthiness is meaningful."""
        source = """
def test_filters(items):
    assert [x for x in items if x > 0] == [1]
"""
        assert "assertions.always_true" not in self._rules(source, "test_filters")

    def test_detects_uncalled_mock_assertion(self) -> None:
        """``assert mock.assert_called_once`` is always true -- it is never called.

        Ruff's PGH005 catches the bare-statement form but not this one, where the
        reference hides inside an ``assert``.
        """
        source = """
def test_calls_service(mock_svc):
    assert mock_svc.assert_called_once
"""
        assert "assertions.uncalled_assertion" in self._rules(source, "test_calls_service")

    def test_detects_uncalled_called_once_property(self) -> None:
        source = """
def test_calls_service(mock_svc):
    assert mock_svc.called_once
"""
        assert "assertions.uncalled_assertion" in self._rules(source, "test_calls_service")

    def test_called_mock_assertion_is_fine(self) -> None:
        source = """
def test_calls_service(mock_svc):
    mock_svc.assert_called_once()
"""
        assert "assertions.uncalled_assertion" not in self._rules(source, "test_calls_service")

    def test_plain_attribute_assert_is_fine(self) -> None:
        """Only assertion-shaped attribute names are suspicious."""
        source = """
def test_flag(result):
    assert result.is_valid
"""
        assert "assertions.uncalled_assertion" not in self._rules(source, "test_flag")

    def test_detects_assertion_on_a_patched_target(self) -> None:
        """Asserting on the thing you patched verifies unittest.mock, not your code."""
        source = """
@mock.patch("pkg.svc.fetch")
def test_fetches(mock_fetch):
    mock_fetch.return_value = 5
    assert pkg.svc.fetch() == 5
"""
        assert "assertions.mock_tautology" in self._rules(source, "test_fetches")

    def test_detects_tautology_through_a_shorter_import_path(self) -> None:
        """``svc.fetch()`` still matches a ``pkg.svc.fetch`` patch target."""
        source = """
@mock.patch("pkg.svc.fetch")
def test_fetches(mock_fetch):
    mock_fetch.return_value = 5
    assert svc.fetch() == 5
"""
        assert "assertions.mock_tautology" in self._rules(source, "test_fetches")

    def test_patching_a_dependency_and_asserting_on_real_code_is_fine(self) -> None:
        """The correct pattern: the patched call is an input, not the subject."""
        source = """
@mock.patch("pkg.svc.fetch")
def test_doubles(mock_fetch):
    mock_fetch.return_value = 5
    assert pkg.svc.double_it() == 10
"""
        assert "assertions.mock_tautology" not in self._rules(source, "test_doubles")

    def test_asserting_on_the_mock_object_is_fine(self) -> None:
        """Checking that a dependency was called is a wiring check, not a tautology."""
        source = """
@mock.patch("pkg.svc.fetch")
def test_calls_dependency(mock_fetch):
    pkg.svc.run()
    mock_fetch.assert_called_once()
"""
        assert "assertions.mock_tautology" not in self._rules(source, "test_calls_dependency")

    def test_stores_metadata(self) -> None:
        source = """
def test_with_assertions():
    x = 1
    assert x == 1
    assert x > 0
    assert True  # trivial
"""
        config = ReviewConfig()
        analyzer = AssertionsAnalyzer(config)
        test_info = make_test_info(source.strip(), "test_with_assertions")

        result = analyzer.analyze(test_info)

        assert result.metadata["assertion_count"] == 3
        assert result.metadata["trivial_count"] == 1


def _rules(source: str) -> list[str]:
    info = make_test_info(source.strip())
    return [issue.rule for issue in AssertionsAnalyzer(ReviewConfig()).analyze(info).issues]


class TestNestedHelpers:
    def test_assertions_in_unused_helper_do_not_count(self) -> None:
        source = """
def test_example():
    def check():
        assert compute(1) == 2
    compute(1)
"""
        info = make_test_info(source.strip())
        issues = AssertionsAnalyzer(ReviewConfig()).analyze(info).issues

        assert [i.rule for i in issues] == ["assertions.missing"]
        assert "'check'" in issues[0].message

    @pytest.mark.parametrize(
        "use",
        ["check()", "run_all(check)", "callbacks = [check]"],
    )
    def test_assertions_in_used_helper_count(self, use: str) -> None:
        source = f"""
def test_example():
    def check():
        assert compute(1) == 2
    {use}
"""
        assert "assertions.missing" not in _rules(source)

    def test_helper_used_only_by_another_used_helper_counts(self) -> None:
        source = """
def test_example():
    def inner():
        assert compute(1) == 2
    def outer():
        inner()
    outer()
"""
        assert "assertions.missing" not in _rules(source)


class TestLocalMockTautology:
    @pytest.mark.parametrize(
        "body",
        [
            "m = MagicMock(return_value=10)\n    assert m() == 10",
            "m = mock.Mock()\n    m.get.return_value = 3\n    assert m.get() == 3",
            "m = MagicMock()\n    m.get.return_value = 3\n    assert m.get.return_value == 3",
            "m = create_autospec(fetch, return_value=1)\n    assert m() == 1",
            "m = mocker.AsyncMock()\n    assert m.side_effect is None",
        ],
    )
    def test_detected(self, body: str) -> None:
        assert "assertions.mock_tautology" in _rules(f"def test_example():\n    {body}\n")

    @pytest.mark.parametrize(
        "body",
        [
            # the mock is passed to the code under test
            "m = MagicMock(return_value=10)\n    assert double(m) == 20",
            # wiring checks on the mock itself
            "m = MagicMock()\n    run(m)\n    assert m.call_count == 1",
            "m = MagicMock()\n    run(m)\n    assert m.call_args == mock.call(1)",
            # wraps= forwards to the real object
            "m = MagicMock(wraps=real)\n    assert m.compute() == 4",
            # rebound to a non-mock
            "m = MagicMock()\n    m = Real()\n    assert m.compute() == 4",
        ],
    )
    def test_not_detected(self, body: str) -> None:
        assert "assertions.mock_tautology" not in _rules(f"def test_example():\n    {body}\n")


class TestFakeMockAssertion:
    @pytest.mark.parametrize(
        "line",
        ["assert m.called_once_with(1)", "m.called_with(1)", "assert m.has_calls([])"],
    )
    def test_detected(self, line: str) -> None:
        source = f"def test_example():\n    run(m)\n    {line}\n"
        assert "assertions.fake_mock_assertion" in _rules(source)

    def test_real_mock_assertion_not_detected(self) -> None:
        source = "def test_example():\n    run(m)\n    m.assert_called_once_with(1)\n"
        assert _rules(source) == []


class TestApprox:
    def test_bare_approx_is_not_an_assertion(self) -> None:
        source = "def test_example():\n    pytest.approx(compute(1))\n"
        assert _rules(source) == ["assertions.missing"]

    def test_approx_inside_assert_counts(self) -> None:
        source = "def test_example():\n    assert compute(1) == pytest.approx(2.0)\n"
        assert _rules(source) == []


def test_fake_mock_assertion_on_local_mock_reported_once() -> None:
    source = (
        "def test_example():\n    m = MagicMock()\n    run(m)\n    assert m.called_once_with(1)\n"
    )
    assert _rules(source) == ["assertions.fake_mock_assertion"]


@pytest.mark.parametrize(
    "call",
    [
        "result.stdout.fnmatch_lines(['*ok*'])",
        "result.stdout.re_match_lines([r'ok'])",
        "result.stdout.no_fnmatch_line('*bad*')",
        "result.stdout.no_re_match_line(r'bad')",
    ],
)
def test_pytester_line_matchers_count_as_assertions(call: str) -> None:
    source = f"def test_example(pytester):\n    result = pytester.runpytest()\n    {call}\n"
    assert _rules(source) == []


class TestTrivialComparisons:
    @staticmethod
    def _trivial(source: str) -> list[tuple[str, Severity]]:
        info = make_test_info(source.strip())
        issues = AssertionsAnalyzer(ReviewConfig()).analyze(info).issues
        return [(i.message, i.severity) for i in issues if i.rule == "assertions.trivial"]

    @pytest.mark.parametrize("compare", ["C(1) == C(1)", "hash(C(1)) == hash(C(1))", "f() is f()"])
    def test_comparing_two_calls_is_not_trivial(self, compare: str) -> None:
        assert self._trivial(f"def test_example():\n    assert {compare}\n") == []

    @pytest.mark.parametrize("compare", ["x is x", "x.a == x.a"])
    def test_value_with_itself_is_error(self, compare: str) -> None:
        found = self._trivial(f"def test_example():\n    x = make()\n    assert {compare}\n")
        assert found == [("Trivial assertion: comparing value to itself", Severity.ERROR)]

    @pytest.mark.parametrize("literal", ["1", "'text'"])
    def test_truthy_constant_is_trivial(self, literal: str) -> None:
        found = self._trivial(f"def test_example():\n    assert {literal}\n")
        assert found == [(f"Trivial assertion: assert {literal} (always truthy)", Severity.ERROR)]


class TestExistenceOnly:
    @pytest.mark.parametrize(
        "asserts",
        [
            "assert result is not None",
            "assert isinstance(result, dict)",
            "assert hasattr(result, 'items')",
            "assert callable(result)",
            "assert len(result) > 0",
            "assert len(result) >= 1",
            "assert result",
            "assert result is not None\n    assert isinstance(result, dict)",
        ],
    )
    def test_detected(self, asserts: str) -> None:
        source = f"def test_example():\n    result = parse()\n    {asserts}\n"
        assert _rules(source) == ["assertions.existence_only"]

    @pytest.mark.parametrize(
        "asserts",
        [
            # a value check alongside the existence check
            "assert result is not None\n    assert result['a'] == 1",
            # truthiness of a call or attribute checks a computed boolean
            "assert result.ok",
            "assert is_valid(result)",
            "assert result is None",
            "assert len(result) == 2",
            # a regex match
            "assert re.search('a', result) is not None",
            # another verification route
            "assert result is not None\n    mock.assert_called_once()",
        ],
    )
    def test_not_detected(self, asserts: str) -> None:
        source = f"def test_example():\n    result = parse()\n    {asserts}\n"
        assert "assertions.existence_only" not in _rules(source)

    def test_is_info(self) -> None:
        info = make_test_info("def test_example():\n    assert parse() is not None\n")
        issues = AssertionsAnalyzer(ReviewConfig()).analyze(info).issues
        assert [i.severity for i in issues] == [Severity.INFO]
