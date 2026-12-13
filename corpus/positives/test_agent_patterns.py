"""Labelled weak-test patterns typical of agent-written tests, plus healthy controls.

Every test passes when run. Each carries one label on the line above its def
(or above its decorators):

    # expect: rule.a, rule.b   these rules must fire
    # expect: gap:<name>       a real defect no rule catches yet
    # expect: ok               healthy control: no WARNING+ finding allowed

Measured by ``scripts/measure.py positives``.
"""

import os
from unittest import mock
from unittest.mock import MagicMock

import pytest


def double(x):
    return x * 2


def parse(text):
    key, _, value = text.partition("=")
    return {key: value}


class Service:
    def __init__(self, client):
        self.client = client

    def total(self):
        return sum(self.client.fetch())


# --- verifies nothing -------------------------------------------------------


# expect: assertions.missing
def test_no_crash():
    double(3)


# expect: assertions.missing
def test_prints_result():
    print(double(2))


# expect: assertions.missing
def test_approx_without_assert():
    pytest.approx(double(1.5))


# expect: assertions.missing
def test_assertions_in_unused_helper():
    def check(value):
        assert value == 4

    double(2)


# expect: assertions.missing, smells.try_except_in_test
def test_try_except_pass():
    try:
        double(None)
    except TypeError:
        pass


# expect: gap:recompute_expected
def test_recomputes_expected():
    assert double(5) == double(5)


# expect: gap:tautology_via_alias
def test_alias_of_result():
    result = double(1)
    expected = result
    assert result == expected


# expect: gap:or_tautology
def test_or_tautology():
    result = double(1)
    assert result == 2 or result != 2


# --- mock tautologies -------------------------------------------------------


# expect: assertions.mock_tautology
def test_local_mock_returns_configured_value():
    client = MagicMock(return_value=10)
    assert client() == 10


# expect: assertions.mock_tautology
def test_reads_back_return_value():
    client = MagicMock()
    client.fetch.return_value = [1, 2]
    assert client.fetch.return_value == [1, 2]


# expect: assertions.mock_tautology
@mock.patch("os.getcwd")
def test_asserts_on_patched_target(getcwd):
    getcwd.return_value = "/fake"
    assert os.getcwd() == "/fake"


# expect: assertions.fake_mock_assertion
def test_misspelled_mock_assertion():
    # unsafe=True: Python 3.12+ raises AttributeError otherwise; 3.9-3.11 pass.
    client = MagicMock(unsafe=True)
    client(1)
    assert client.called_once_with(1)


# expect: gap:calls_patched_target_then_checks_call
@mock.patch("os.getcwd")
def test_calls_patched_target_directly(getcwd):
    os.getcwd()
    getcwd.assert_called_once()


# --- cannot fail ------------------------------------------------------------


# expect: smells.ignored_test
@pytest.mark.xfail(reason="flaky")
def test_non_strict_xfail():
    assert double(2) == 4


# expect: smells.swallowed_assertion, smells.try_except_in_test
def test_swallows_assertion():
    try:
        assert double(2) == 5
    except AssertionError:
        pass


# expect: smells.early_return, vacuity.no_assertion_ran
def test_early_return():
    return
    assert double(2) == 4  # noqa


# expect: smells.vacuous_loop, vacuity.no_assertion_ran
@pytest.mark.parametrize("items", [[]])
def test_loop_over_empty_case(items):
    for item in items:
        assert double(item) == item * 2


# expect: smells.vacuous_loop, vacuity.no_assertion_ran
def test_loop_over_filtered_empty():
    results = [x for x in [1, 2, 3] if x > 5]
    for value in results:
        assert value > 5


# expect: vacuity.no_assertion_ran
def test_untaken_branch():
    result = double(2)
    if result > 100:
        assert result == 200


# --- existence-only assertions ----------------------------------------------


# expect: assertions.existence_only
def test_result_is_not_none():
    assert double(2) is not None


# expect: assertions.existence_only
def test_result_isinstance():
    assert isinstance(parse("a=1"), dict)


# expect: gap:existence_only_call_truthiness
def test_result_truthy():
    assert parse("a=1")


# expect: assertions.existence_only
def test_result_has_attribute():
    service = Service(MagicMock())
    assert hasattr(service, "total")


# expect: assertions.existence_only
def test_result_nonempty():
    assert len(parse("a=1")) > 0


# expect: assertions.existence_only
def test_several_existence_checks():
    result = parse("a=1")
    assert result is not None
    assert isinstance(result, dict)
    assert len(result) > 0


# --- healthy controls -------------------------------------------------------


# expect: ok
def test_double_value():
    assert double(3) == 6


# expect: ok
def test_parse_exact():
    assert parse("a=1") == {"a": "1"}


# expect: ok
def test_existence_then_value():
    result = parse("a=1")
    assert result is not None
    assert result["a"] == "1"


# expect: ok
def test_isinstance_then_value():
    result = double(2.5)
    assert isinstance(result, float)
    assert result == pytest.approx(5.0)


# expect: ok
def test_returns_none_by_contract():
    assert os.environ.get("PYTEST_REVIEW_CORPUS_UNSET_VARIABLE") is None


# expect: ok
def test_raises_on_bad_input():
    with pytest.raises(TypeError, match="unsupported operand"):
        double(None)


# expect: ok
def test_mock_dependency_assert_on_sut():
    client = MagicMock()
    client.fetch.return_value = [1, 2, 3]
    assert Service(client).total() == 6
    client.fetch.assert_called_once_with()


# expect: ok
def test_mock_wraps_real_object():
    wrapped = MagicMock(wraps=double)
    assert wrapped(4) == 8


# expect: ok
@pytest.mark.parametrize(("given", "expected"), [(1, 2), (2, 4), (0, 0)])
def test_parametrized(given, expected):
    assert double(given) == expected


# expect: ok
def test_loop_with_length_check():
    values = [double(x) for x in range(3)]
    assert len(values) == 3
    for value in values:
        assert value % 2 == 0


# expect: ok
@pytest.mark.skipif(os.name == "nt", reason="posix paths")
def test_platform_gate():
    assert os.path.join("a", "b") == "a/b"


# expect: ok
@pytest.mark.xfail(strict=True, reason="known bug")
def test_strict_xfail():
    assert double(2) == 5
