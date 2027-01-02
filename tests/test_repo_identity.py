"""Tests for scripts.repo_identity: GITHUB_REPOSITORY when it is a well-formed owner/name, else nothing and no guess."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import repo_identity


def test_ci_repository_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", " example-org/example-repo\n")
    assert repo_identity.full_name() == "example-org/example-repo"
    assert repo_identity.from_environment() == "example-org/example-repo"


def test_unset_environment_names_no_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert repo_identity.from_environment() is None
    with pytest.raises(repo_identity.RepositoryUnknown, match="GITHUB_REPOSITORY is not an owner/name"):
        repo_identity.full_name()


@pytest.mark.parametrize("value", ["", "   ", "example-org", "/example-repo", "example-org/", "a/b/c", "example-org//x"])
def test_malformed_environment_names_no_repository(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", value)
    assert repo_identity.from_environment() is None
    with pytest.raises(repo_identity.RepositoryUnknown):
        repo_identity.full_name()


def test_the_module_holds_no_repository_name() -> None:
    assert repo_identity.__file__ is not None
    assert "otl-labs" not in Path(repo_identity.__file__).read_text(encoding="utf-8")
