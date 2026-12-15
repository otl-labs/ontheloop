"""The scope-boundary fixture repos commit under a signing global git config (rec-6141)."""

from __future__ import annotations

from pathlib import Path

import pytest

from .conftest import _commit_all, _git, _init_repo


def test_init_repo_disables_commit_signing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "gitconfig"
    config.write_text('[commit]\n\tgpgsign = true\n[gpg]\n\tformat = ssh\n[gpg "ssh"]\n\tprogram = /nonexistent/signer\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "f.txt").write_text("x", encoding="utf-8")
    assert len(_commit_all(repo, "base")) == 40
    assert _git(repo, ["config", "--get", "commit.gpgsign"]).stdout.strip() == "false"
