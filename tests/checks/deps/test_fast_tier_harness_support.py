from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks.deps import fast_tier_harness_support as support


def _requirements(root: Path, fast: str = "fast\n", dev: str = "dev\n") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "requirements-fast.txt").write_text(fast, encoding="utf-8")
    (root / "requirements-dev.txt").write_text(dev, encoding="utf-8")


def test_environment_fingerprint_is_content_addressed_and_requires_both_inputs(tmp_path: Path) -> None:
    _requirements(tmp_path)
    first = support.environment_fingerprint(tmp_path)
    _requirements(tmp_path, fast="changed\n")
    assert support.environment_fingerprint(tmp_path) != first
    (tmp_path / "requirements-dev.txt").unlink()
    with pytest.raises(support.HarnessError, match="required fast-tier environment input"):
        support.environment_fingerprint(tmp_path)


def test_the_package_ties_the_environment_to_its_checkout(tmp_path: Path) -> None:
    prints = []
    for name in ("one", "two"):
        repo = tmp_path / name
        _requirements(repo)
        bare = support.environment_fingerprint(repo)
        assert support.package_args(repo) == []
        package = repo / support.PACKAGE
        package.mkdir(parents=True)
        (package / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        assert support.package_args(repo) == ["-e", f"{package}[aws,github]"]
        prints += [bare, support.environment_fingerprint(repo)]

    assert prints[0] == prints[2]
    assert len(set(prints)) == 3
