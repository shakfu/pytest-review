"""Measure rule recall on labelled weak tests and firing rates on healthy suites.

    python scripts/measure.py positives          # labelled corpus, static + runtime
    python scripts/measure.py negatives          # pinned healthy suites, static only
    python scripts/measure.py negatives --show assertions.missing

Labels and method: ``docs/dev/measurement.md``.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from pytest_review.analyzers import (
    AssertionsAnalyzer,
    IsolationStaticAnalyzer,
    PatternsAnalyzer,
    SmellsAnalyzer,
)
from pytest_review.analyzers.base import (
    Issue,
    Severity,
    TestItemInfo,
    parse_suppressed_rules,
    suppression_scope,
)
from pytest_review.config import ReviewConfig

ROOT = Path(__file__).resolve().parent.parent
POSITIVES = ROOT / "corpus" / "positives"
CACHE = ROOT / ".corpus-cache"

# name: (repository, pinned commit, test directory)
NEGATIVES = {
    "attrs": (
        "https://github.com/python-attrs/attrs.git",
        "d58e3a2c63cb392ffae9503ba49f547a3033a403",
        "tests",
    ),
    "click": (
        "https://github.com/pallets/click.git",
        "656c391b60c93f2cb052967f7e9c66a8d678900d",
        "tests",
    ),
    "httpx": (
        "https://github.com/encode/httpx.git",
        "e347fb5e93b91f7cf63a575f595f33db8d90fe20",
        "tests",
    ),
    "requests": (
        "https://github.com/psf/requests.git",
        "76dfda3dbbe33933fa68700320ad889a3b97aa6a",
        "tests",
    ),
}

_RANK = {Severity.INFO: 0, Severity.WARNING: 1, Severity.ERROR: 2}


# --- positives --------------------------------------------------------------


@dataclass
class Label:
    test: str
    expected: frozenset[str]
    gap: str | None
    control: bool


def read_labels(path: Path) -> list[Label]:
    """Labels from the ``# expect:`` comment above each test function."""
    source = path.read_text()
    labels = []
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test"):
            continue
        header = suppression_scope(source, node).splitlines()
        tags = [line.split("# expect:", 1)[1].strip() for line in header if "# expect:" in line]
        if len(tags) != 1:
            raise SystemExit(f"{path.name}:{node.lineno}: {node.name} needs one '# expect:' label")
        tag = tags[0]
        if tag == "ok":
            labels.append(Label(node.name, frozenset(), None, True))
        elif tag.startswith("gap:"):
            labels.append(Label(node.name, frozenset(), tag[4:], False))
        else:
            rules = {r.strip() for r in tag.split(",")}
            if sys.version_info < (3, 12):  # the vacuity analyzer needs sys.monitoring
                rules = {r for r in rules if not r.startswith("vacuity.")}
            labels.append(Label(node.name, frozenset(rules), None, False))
    return labels


def run_positives() -> int:
    """Run the corpus under ``--review`` and compare findings with labels."""
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(POSITIVES),
                "--review",
                "--review-min-severity=info",
                "--review-format=json",
                f"--review-output={report}",
                "-p",
                "no:cacheprovider",
                "-q",
            ],
            cwd=POSITIVES,
            capture_output=True,
            text=True,
            check=False,
        )
        issues = json.loads(report.read_text())["issues"]

    found: dict[str, set[str]] = defaultdict(set)
    found_warn: dict[str, set[str]] = defaultdict(set)
    for issue in issues:
        name = (issue["test_name"] or "").split("[", 1)[0]
        found[name].add(issue["rule"])
        if issue["severity"] != "info":
            found_warn[name].add(issue["rule"])

    labels = [label for path in sorted(POSITIVES.glob("test_*.py")) for label in read_labels(path)]
    failures = []
    caught = defects = 0
    gaps: Counter[str] = Counter()
    gap_hits = []
    for label in labels:
        got = found.get(label.test, set())
        if label.control:
            if found_warn.get(label.test):
                failures.append(f"FALSE POSITIVE {label.test}: {sorted(found_warn[label.test])}")
        elif label.gap:
            gaps[label.gap] += 1
            if got:
                gap_hits.append(f"{label.test} ({label.gap}): {sorted(got)}")
        else:
            defects += 1
            missing = label.expected - got
            if missing:
                failures.append(
                    f"MISSED {label.test}: expected {sorted(missing)}, got {sorted(got)}"
                )
            else:
                caught += 1
            extra = got - label.expected
            if extra:
                failures.append(f"UNEXPECTED {label.test}: {sorted(extra)}")

    controls = sum(label.control for label in labels)
    print(f"Labelled defects caught: {caught}/{defects}")
    print(f"Known gaps (no rule yet): {sum(gaps.values())} tests")
    for name, count in sorted(gaps.items()):
        print(f"  {name}: {count}")
    for line in gap_hits:
        print(f"  gap now has findings: {line}")
    print(f"Healthy controls: {controls}")
    for line in failures:
        print(line)
    return 1 if failures else 0


# --- negatives --------------------------------------------------------------


def fetch(name: str) -> Path:
    """Check out the pinned commit of a negative-corpus repository."""
    url, commit, _ = NEGATIVES[name]
    repo = CACHE / name
    marker = repo / ".pinned"
    if marker.exists() and marker.read_text() == commit:
        return repo
    repo.mkdir(parents=True, exist_ok=True)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    if not (repo / ".git").exists():
        git("init", "-q")
        git("remote", "add", "origin", url)
    git("fetch", "-q", "--depth", "1", "origin", commit)
    git("checkout", "-q", "--force", "FETCH_HEAD")
    marker.write_text(commit)
    return repo


def collect(path: Path) -> list[TestItemInfo]:
    """Test functions as pytest's default collection finds them, without importing."""
    source = path.read_text()
    tree = ast.parse(source)
    found: list[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str | None]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append((node, None))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            found.extend(
                (child, node.name)
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
    return [
        TestItemInfo(
            name=node.name,
            file_path=path,
            line=node.lineno,
            node=node,
            source=ast.get_source_segment(source, node) or "",
            class_name=class_name,
            suppressed_rules=parse_suppressed_rules(suppression_scope(source, node)),
        )
        for node, class_name in found
        if node.name.startswith("test")
    ]


def run_negatives(show: str | None) -> int:
    config = ReviewConfig()
    analyzers = [
        cls(config)
        for cls in (AssertionsAnalyzer, PatternsAnalyzer, IsolationStaticAnalyzer, SmellsAnalyzer)
    ]
    totals: Counter[str] = Counter()
    severities: dict[str, str] = {}
    tests_total = 0
    shown: list[Issue] = []
    print(f"{'suite':<10} {'tests':>6} {'warn+':>6} {'info':>6}")
    for name in NEGATIVES:
        repo = fetch(name)
        files = sorted(
            p
            for p in (repo / NEGATIVES[name][2]).rglob("*.py")
            if p.name.startswith("test_") or p.name.endswith("_test.py")
        )
        tests = [t for f in files for t in collect(f)]
        counts: Counter[Severity] = Counter()
        for test in tests:
            for analyzer in analyzers:
                for issue in analyzer.analyze(test).issues:
                    totals[issue.rule] += 1
                    severities[issue.rule] = issue.severity.value
                    counts[issue.severity] += 1
                    if issue.rule == show:
                        shown.append(issue)
        tests_total += len(tests)
        warn = counts[Severity.WARNING] + counts[Severity.ERROR]
        print(f"{name:<10} {len(tests):>6} {warn:>6} {counts[Severity.INFO]:>6}")

    print(f"\n{'rule':<36} {'sev':<8} {'hits':>5} {'per 1k tests':>12}")
    for rule, count in totals.most_common():
        print(f"{rule:<36} {severities[rule]:<8} {count:>5} {1000 * count / tests_total:>12.1f}")
    for issue in shown:
        print(
            f"{issue.file_path.relative_to(CACHE)}:{issue.line} [{issue.test_name}] {issue.message}"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("corpus", choices=["positives", "negatives"])
    parser.add_argument("--show", metavar="RULE", help="negatives: list findings for RULE")
    args = parser.parse_args()
    if args.corpus == "positives":
        return run_positives()
    return run_negatives(args.show)


if __name__ == "__main__":
    raise SystemExit(main())
