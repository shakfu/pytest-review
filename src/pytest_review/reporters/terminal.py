"""Terminal reporter for pytest-review."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

from pytest_review.analyzers.base import Severity

if TYPE_CHECKING:
    from _pytest.terminal import TerminalReporter as PytestTerminalReporter

    from pytest_review.analyzers.base import AnalyzerResult, Issue

_SEVERITY_RANK = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


def sorted_issues(results: list[AnalyzerResult]) -> list[Issue]:
    """Flatten *results* into issues ordered by severity (errors first), file, line."""
    issues = [issue for result in results for issue in result.issues]
    issues.sort(key=lambda i: (_SEVERITY_RANK[i.severity], str(i.file_path or ""), i.line or 0))
    return issues


def format_location(issue: Issue) -> str:
    """Return ``path:line``, with the path relative to the cwd when it is beneath it."""
    if not issue.file_path:
        return ""
    path = Path(issue.file_path)
    with contextlib.suppress(ValueError, OSError):
        path = path.resolve().relative_to(Path.cwd().resolve())
    return f"{path}:{issue.line}" if issue.line else str(path)


def format_concise(issue: Issue) -> str:
    """One line per issue: ``path:line: rule [test] message``."""
    location = format_location(issue) or issue.test_name or ""
    test = f" [{issue.test_name}]" if issue.test_name and issue.file_path else ""
    return f"{location}: {issue.rule}{test} {issue.message}"


class TerminalReporter:
    """Formats and outputs review results to the terminal."""

    SEVERITY_SYMBOLS = {
        "info": "i",
        "warning": "!",
        "error": "X",
    }

    SEVERITY_COLORS = {
        "info": "cyan",
        "warning": "yellow",
        "error": "red",
    }

    def __init__(self, terminal: PytestTerminalReporter) -> None:
        self._terminal = terminal
        self._tw = terminal._tw

    def write_header(self) -> None:
        """Write the review section header."""
        self._tw.sep("=", "pytest-review: Test Quality Report", bold=True)

    def write_issue(self, issue: Issue) -> None:
        """Write a single issue to the terminal."""
        severity = issue.severity.value
        symbol = self.SEVERITY_SYMBOLS.get(severity, "?")
        color = self.SEVERITY_COLORS.get(severity, "white")

        # Format: [X] path:line rule [test_name] message
        self._tw.write(f"  [{symbol}] ", **{color: True})
        location = format_location(issue)
        if location:
            self._tw.write(f"{location} ")
        self._tw.write(f"{issue.rule} ")
        if issue.test_name:
            self._tw.write(f"[{issue.test_name}] ", bold=True)
        self._tw.line(issue.message)

        if issue.suggestion:
            self._tw.line(f"      Suggestion: {issue.suggestion}", cyan=True)

    def write_results(self, results: list[AnalyzerResult]) -> None:
        """Write all issues, errors first, then by file and line."""
        issues = sorted_issues(results)
        if not issues:
            self._tw.line("  No quality issues found.", green=True)
            return
        for issue in issues:
            self.write_issue(issue)

    def write_summary(self, results: list[AnalyzerResult], total_tests: int) -> None:
        """Write summary statistics."""
        error_count = sum(1 for r in results for i in r.issues if i.severity.value == "error")
        warning_count = sum(1 for r in results for i in r.issues if i.severity.value == "warning")
        info_count = sum(1 for r in results for i in r.issues if i.severity.value == "info")

        self._tw.sep("-", "Summary")
        self._tw.line(f"  Tests analyzed: {total_tests}")

        if error_count > 0:
            self._tw.line(f"  Errors: {error_count}", red=True, bold=True)
        if warning_count > 0:
            self._tw.line(f"  Warnings: {warning_count}", yellow=True)
        if info_count > 0:
            self._tw.line(f"  Info: {info_count}", cyan=True)

        total_issues = error_count + warning_count + info_count
        if total_issues == 0:
            self._tw.line("  Quality: EXCELLENT", green=True, bold=True)
        elif error_count == 0:
            self._tw.line("  Quality: GOOD (no errors)", green=True)
        else:
            self._tw.line("  Quality: NEEDS IMPROVEMENT", red=True)

    def write_score(self, score: float) -> None:
        """Write the overall quality score."""
        grade = self._score_to_grade(score)

        self._tw.line()
        self._tw.write("  Overall Score: ", bold=True)

        color = "green" if score >= 80 else "yellow" if score >= 60 else "red"
        self._tw.line(f"{score:.1f}/100 ({grade})", **{color: True, "bold": True})

    @staticmethod
    def _score_to_grade(score: float) -> str:
        """Convert numeric score to letter grade."""
        if score >= 90:
            return "A"
        if score >= 80:
            return "B"
        if score >= 70:
            return "C"
        if score >= 60:
            return "D"
        return "F"

    def write_performance_stats(self, stats: dict[str, float]) -> None:
        """Write aggregate performance statistics."""
        if not stats:
            return

        self._tw.sep("-", "Performance")
        self._tw.line(f"  Tests timed: {int(stats['count'])}")
        self._tw.line(f"  Total: {stats['total_ms']:.0f}ms")
        self._tw.line(
            f"  Mean: {stats['avg_ms']:.0f}ms | "
            f"Median: {stats['median_ms']:.0f}ms | "
            f"P95: {stats['p95_ms']:.0f}ms"
        )
        self._tw.line(f"  Min: {stats['min_ms']:.0f}ms | Max: {stats['max_ms']:.0f}ms")

        slow = int(stats.get("slow_count", 0))
        very_slow = int(stats.get("very_slow_count", 0))
        if very_slow > 0:
            self._tw.line(f"  Slow: {slow} | Very slow: {very_slow}", yellow=True)
        elif slow > 0:
            self._tw.line(f"  Slow: {slow}", yellow=True)

    def write_footer(self) -> None:
        """Write the closing separator."""
        self._tw.sep("=")
