"""Tests for --review-diff mode."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from pytest_review.plugin import ReviewPlugin


def _fake_git(
    branch: str,
    committed: str = "",
    worktree: str = "",
    untracked: str = "",
    root: str = "/repo",
) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Fake ``subprocess.run`` for the git commands ``_get_changed_files`` issues."""

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        def ok(out: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, out, "")

        if cmd[:3] == ["git", "rev-parse", "--verify"]:
            return ok() if cmd[3] == branch else subprocess.CompletedProcess(cmd, 1, "", "e")
        if cmd == ["git", "rev-parse", "--show-toplevel"]:
            return ok(root + "\n")
        if cmd == ["git", "diff", "--name-only", f"{branch}...HEAD"]:
            return ok(committed)
        if cmd == ["git", "diff", "--name-only", "HEAD"]:
            return ok(worktree)
        if cmd == ["git", "ls-files", "--others", "--exclude-standard"]:
            return ok(untracked)
        return subprocess.CompletedProcess(cmd, 1, "", "unexpected command")

    return fake_run


class TestGetChangedFiles:
    """Unit tests for _get_changed_files."""

    def _make_plugin(self) -> ReviewPlugin:
        """Create a minimal ReviewPlugin with a mock config."""

        class FakeConfig:
            def getoption(self, name: str, default: object = None) -> object:
                return default

        return ReviewPlugin(FakeConfig())

    def test_auto_detects_main_branch(self) -> None:
        plugin = self._make_plugin()

        fake_run = _fake_git(branch="main", committed="tests/test_foo.py\n")

        with patch("pytest_review.plugin.subprocess.run", side_effect=fake_run):
            result = plugin._get_changed_files("auto")

        assert result is not None
        assert any(p.name == "test_foo.py" for p in result)

    def test_auto_falls_back_to_master(self) -> None:
        plugin = self._make_plugin()

        fake_run = _fake_git(branch="master", committed="tests/test_bar.py\n")

        with patch("pytest_review.plugin.subprocess.run", side_effect=fake_run):
            result = plugin._get_changed_files("auto")

        assert result is not None
        assert any(p.name == "test_bar.py" for p in result)

    def test_auto_warns_when_no_branch_found(self) -> None:
        plugin = self._make_plugin()

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1, "", "not found")

        with (
            patch("pytest_review.plugin.subprocess.run", side_effect=fake_run),
            pytest.warns(UserWarning, match="could not detect base branch"),
        ):
            result = plugin._get_changed_files("auto")

        assert result is None

    def test_explicit_base_branch(self) -> None:
        plugin = self._make_plugin()

        fake_run = _fake_git(branch="develop", committed="src/foo.py\n")

        with patch("pytest_review.plugin.subprocess.run", side_effect=fake_run):
            result = plugin._get_changed_files("develop")

        assert result is not None
        assert any(p.name == "foo.py" for p in result)

    def test_git_diff_failure_returns_none(self) -> None:
        plugin = self._make_plugin()

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1, "", "fatal: bad revision")

        with (
            patch("pytest_review.plugin.subprocess.run", side_effect=fake_run),
            pytest.warns(UserWarning, match="git diff failed"),
        ):
            result = plugin._get_changed_files("main")

        assert result is None

    def test_includes_uncommitted_and_untracked_files(self) -> None:
        plugin = self._make_plugin()
        fake_run = _fake_git(
            branch="main",
            committed="tests/test_committed.py\n",
            worktree="tests/test_edited.py\n",
            untracked="tests/test_new.py\n",
        )

        with patch("pytest_review.plugin.subprocess.run", side_effect=fake_run):
            result = plugin._get_changed_files("main")

        assert result is not None
        assert {p.name for p in result} == {
            "test_committed.py",
            "test_edited.py",
            "test_new.py",
        }

    def test_paths_resolve_against_repo_root_not_cwd(self, tmp_path: Path) -> None:
        plugin = self._make_plugin()
        fake_run = _fake_git(branch="main", committed="tests/test_a.py\n", root=str(tmp_path))

        with patch("pytest_review.plugin.subprocess.run", side_effect=fake_run):
            result = plugin._get_changed_files("main")

        assert result == {(tmp_path / "tests" / "test_a.py").resolve()}


class TestDiffModeIntegration:
    """Integration tests using pytester."""

    def test_diff_option_is_accepted(self, pytester: pytest.Pytester) -> None:
        pytester.makepyfile("""
            def test_diff_option_accepted_by_plugin():
                assert True
        """)
        # --review-diff with explicit branch; even if diff fails, it should
        # fall back gracefully and analyze all tests
        result = pytester.runpytest("--review", "--review-diff=main")
        result.assert_outcomes(passed=1)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture  # type: ignore[untyped-decorator]
def repo(pytester: pytest.Pytester) -> Path:
    """A git repo on ``main`` with one committed, clean test file."""
    root = Path(pytester.path)
    _git(root, "init", "-q", "-b", "main")
    (root / "tests").mkdir()
    (root / "tests" / "test_old.py").write_text("def test_old():\n    pass\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    (root / "tests" / "test_new.py").write_text("def test_new():\n    pass\n")
    return root


class TestDiffModeRealRepo:
    """Diff mode against a real git repository."""

    def test_untracked_test_file_is_analyzed(self, pytester: pytest.Pytester, repo: Path) -> None:
        result = pytester.runpytest("--review", "--review-diff", "-p", "no:cacheprovider")

        result.stdout.fnmatch_lines(["*test_new*Test has no assertions*"])
        assert "test_old" not in "\n".join(
            line for line in result.outlines if "no assertions" in line
        )

    def test_run_from_subdirectory(
        self, pytester: pytest.Pytester, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(repo / "tests")

        result = pytester.runpytest("--review", "--review-diff", "-p", "no:cacheprovider")

        result.stdout.fnmatch_lines(["*Tests analyzed: 1*"])
