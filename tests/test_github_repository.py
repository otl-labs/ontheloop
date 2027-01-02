"""Tests for scripts.github_repository: GITHUB_REPOSITORY, then the project's own setting, then a refusal; never a guess."""

from __future__ import annotations

from pathlib import Path

import pytest

from ontheloop.paths import roots
from scripts import github_repository
from scripts.checks.roadmap import _plan_sidecar_approval
from scripts.checks.verification import _loosening_approval, validate_merge_step
from scripts.convergence_health import approvals, assert_probes
from scripts.roadmap import approved_text_github, approved_words
from scripts.roadmap import approved_text_provenance as prov
from tests.fixtures import merge_step_repos as fx
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401
from tests.fixtures.project_root import project_file_rel

MALFORMED = ["", "   ", "example-org", "/example-repo", "example-org/", "a/b/c", "example-org//x"]


@pytest.fixture(autouse=True)
def _no_environment_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)


def _configure(root: Path, name: str) -> None:
    (root / project_file_rel()).write_text(
        f"schema_version: 1\nports:\n  change_surface:\n    github:\n      repository: {name}\n", encoding="utf-8"
    )


def test_ci_repository_wins_over_the_setting(monkeypatch: pytest.MonkeyPatch, fixture_project: Path) -> None:
    _configure(fixture_project, "configured-org/configured-repo")
    monkeypatch.setenv("GITHUB_REPOSITORY", " example-org/example-repo\n")
    assert github_repository.full_name() == "example-org/example-repo"
    assert github_repository.owner_and_name() == ("example-org", "example-repo")


def test_this_repository_is_named_by_its_own_setting() -> None:
    assert github_repository.full_name() == github_repository.find() == "otl-labs/ontheloop"


@pytest.mark.parametrize("value", MALFORMED)
def test_a_malformed_environment_falls_through_to_the_setting(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", value)
    assert github_repository.full_name() == "otl-labs/ontheloop"


def test_another_project_gets_the_name_in_its_own_settings(fixture_project: Path) -> None:
    _configure(fixture_project, "adopter-org/adopter-repo")
    assert github_repository.full_name() == "adopter-org/adopter-repo"


def test_a_project_that_names_no_repository_is_told_which_setting_to_fill(fixture_project: Path) -> None:
    with pytest.raises(github_repository.RepositoryUnknown, match=github_repository.SETTING_KEY):
        github_repository.full_name()
    assert github_repository.find() is None


def test_a_malformed_setting_is_refused(fixture_project: Path) -> None:
    _configure(fixture_project, "adopter-repo")
    with pytest.raises(github_repository.RepositoryUnknown, match="is not an owner/name"):
        github_repository.full_name()


def test_outside_any_project_the_refusal_is_the_same_type(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OTL_PROJECT_ROOT", raising=False)
    with pytest.raises(github_repository.RepositoryUnknown, match="no project root"):
        github_repository.full_name()


def test_settings_that_cannot_be_read_are_the_same_refusal(fixture_project: Path) -> None:
    (fixture_project / project_file_rel()).write_text("schema_version: 1\nno_such_setting: 1\n", encoding="utf-8")
    with pytest.raises(github_repository.RepositoryUnknown, match="no_such_setting"):
        github_repository.full_name()
    assert github_repository.find() is None


def test_an_installed_package_without_the_settings_schema_is_the_same_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roots, "_CHECKOUT", None)
    with pytest.raises(github_repository.RepositoryUnknown, match="not yet with the package"):
        github_repository.full_name()
    assert github_repository.find() is None


def test_resolve_fills_only_missing_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_REPOSITORY", "example-org/example-repo")
    assert github_repository.resolve(None, None) == ("example-org", "example-repo")
    assert github_repository.resolve("other-org", None) == ("other-org", "example-repo")
    assert github_repository.resolve(None, "other-repo") == ("example-org", "other-repo")
    assert github_repository.resolve("other-org", "other-repo") == ("other-org", "other-repo")


def test_resolve_looks_nothing_up_when_both_parts_are_given(fixture_project: Path) -> None:
    assert github_repository.resolve("other-org", "other-repo") == ("other-org", "other-repo")


def test_each_approval_check_names_the_projects_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    asked: list[str | None] = []

    def resolve(*_args: object, repo: str | None = None, **_kwargs: object) -> tuple[None, str, None]:
        asked.append(repo)
        return None, prov.SKIP, None

    fx.write_sidecar(tmp_path, "demo", [{"id": "b1", "file": "doc.md", "before": "beta", "after": "BETA"}])
    sidecar = approved_words.parse_sidecar((tmp_path / approved_words.sidecar_rel("demo")).read_text(encoding="utf-8"))
    monkeypatch.setattr(approved_text_github, "resolve", resolve)
    for module in (_plan_sidecar_approval, _loosening_approval, validate_merge_step):
        monkeypatch.setattr(module.commit_map, "translator", lambda root: None)
    _plan_sidecar_approval.sidecar_provenance("demo", tmp_path, False, prov.Deadline(30))
    _loosening_approval.read_approval("demo", sidecar, tmp_path, False, prov.Deadline(30))
    validate_merge_step._sidecar_provenance("demo", sidecar, tmp_path, False, prov.Deadline(30))
    assert asked == ["otl-labs/ontheloop"] * 3


@pytest.mark.parametrize(
    "query", ["find_stuck_gated_approvals", "find_unfinished_apply", "find_reconcile_runs_since", "diagnose_stuck_approvals"]
)
def test_an_approvals_query_without_a_name_raises_and_asks_nothing(fixture_project: Path, query: str) -> None:
    asked: list[str] = []
    with pytest.raises(github_repository.RepositoryUnknown, match="ports.change_surface.github.repository"):
        getattr(approvals, query)(gh_caller=asked.append)
    assert asked == []


def test_the_converged_probe_without_a_name_is_unmeasurable(
    monkeypatch: pytest.MonkeyPatch, fixture_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setattr(assert_probes, "read_convergence_record", lambda _client: {"status": "green"})
    assert assert_probes.main_assert_converged(s3_client=None, gh_caller=lambda _url: {}) == 2
    assert "RepositoryUnknown" in capsys.readouterr().out
