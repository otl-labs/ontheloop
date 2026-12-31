"""A plan without a working-tree approved-text sidecar costs no sidecar_state lookup (rec-6363)."""

from __future__ import annotations

import importlib
import subprocess

import pytest


def test_no_sidecar_lookup_for_a_plan_without_a_sidecar(tmp_path, monkeypatch):
    module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
    approved_text = importlib.import_module("scripts.roadmap.approved_text")
    (tmp_path / "docs/plans/approved").mkdir(parents=True)
    (tmp_path / approved_text.sidecar_rel("has")).write_text("x: 1\n", encoding="utf-8")
    monkeypatch.setattr(module._common, "ROOT", tmp_path)
    seen: list[str] = []

    def recorder(slug, root, base):
        seen.append(slug)
        return "unchanged"

    monkeypatch.setattr(approved_text, "sidecar_state", recorder)
    assert module._changed_sidecar_digest("has", "base") is None
    assert module._changed_sidecar_digest("lacks", "base") is None
    assert seen == ["has"]


def _git(root, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _sidecar(slug: str, after: str = "new words") -> str:
    return f"schema_version: 1\nslug: {slug}\nblocks:\n  - {{id: a, file: f.md, before: old words, after: {after}}}\n"


class TestOneDiffRead:
    """The check asks git once per run which sidecars changed, and looks up only those (rec-7734)."""

    _SLUGS = ("kept", "edited", "staged", "gone", "linked", "caf\u00e9")

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
        approved_text = importlib.import_module("scripts.roadmap.approved_text")
        sidecar_reads = importlib.import_module("scripts.checks.roadmap._plan_sidecar_reads")
        (tmp_path / "docs/plans/approved").mkdir(parents=True)
        for slug in self._SLUGS:
            (tmp_path / approved_text.sidecar_rel(slug)).write_text(_sidecar(slug), encoding="utf-8")
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "config", "user.email", "t@example.invalid")
        _git(tmp_path, "config", "user.name", "t")
        _git(tmp_path, "config", "commit.gpgsign", "false")
        _git(tmp_path, "add", "-A")
        _git(tmp_path, "commit", "-qm", "base")
        monkeypatch.setattr(module._common, "ROOT", tmp_path)
        seen: list[str] = []
        real_state = approved_text.sidecar_state

        def recorder(slug, root, base):
            seen.append(slug)
            return real_state(slug, root, base)

        monkeypatch.setattr(approved_text, "sidecar_state", recorder)

        def hold():
            monkeypatch.setattr(sidecar_reads, "_held", {})

        class Repo:
            root = tmp_path
            base = _git(tmp_path, "rev-parse", "HEAD")
            looked_up = seen
            hold_read = staticmethod(hold)

            def path(self, slug):
                return tmp_path / approved_text.sidecar_rel(slug)

            def write(self, slug, after="other words"):
                self.path(slug).write_text(_sidecar(slug, after), encoding="utf-8")

            def digest(self, slug):
                hold()
                return module._changed_sidecar_digest(slug, self.base)

            def digest_of(self, slug):
                return approved_text.digest(approved_text.load_sidecar(slug, tmp_path))

        return Repo()

    def test_an_unchanged_sidecar_costs_no_lookup_and_no_git_show(self, repo, monkeypatch):
        module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
        commands: list[list[str]] = []
        real_run = subprocess.run
        monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: commands.append(cmd) or real_run(cmd, *a, **k))
        repo.hold_read()
        for slug in ("kept", "edited", "staged", "kept"):
            assert module._changed_sidecar_digest(slug, repo.base) is None
        assert repo.looked_up == []
        assert [c[1] for c in commands] == ["diff", "ls-files", "cat-file"]

    def test_modified_staged_and_untracked_yield_the_digest(self, repo):
        repo.write("edited")
        repo.write("staged")
        _git(repo.root, "add", "-A")
        repo.write("edited", "third words")
        repo.write("fresh")
        module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
        repo.hold_read()
        for slug in ("edited", "staged", "fresh"):
            assert module._changed_sidecar_digest(slug, repo.base) == repo.digest_of(slug)
        assert module._changed_sidecar_digest("kept", repo.base) is None
        assert repo.looked_up == ["edited", "staged", "fresh"]

    def test_a_type_change_to_a_symlink_yields_the_digest(self, repo):
        (repo.root / "words.yaml").write_text(_sidecar("linked", "swapped words"), encoding="utf-8")
        repo.path("linked").unlink()
        repo.path("linked").symlink_to(repo.root / "words.yaml")
        assert repo.digest("linked") == repo.digest_of("linked")
        assert repo.looked_up == ["linked"]

    def test_a_symlink_already_on_the_base_is_still_looked_up(self, repo):
        (repo.root / "words.yaml").write_text(_sidecar("linked"), encoding="utf-8")
        repo.path("linked").unlink()
        repo.path("linked").symlink_to("../../../words.yaml")
        _git(repo.root, "add", "-A")
        _git(repo.root, "commit", "-qm", "link")
        repo.base = _git(repo.root, "rev-parse", "HEAD")
        assert repo.digest("linked") == repo.digest_of("linked")
        assert repo.looked_up == ["linked"]

    def test_a_deleted_sidecar_answers_none(self, repo):
        repo.path("gone").unlink()
        assert repo.digest("gone") is None
        assert repo.looked_up == []

    def test_a_name_git_would_quote_is_seen_as_listed(self, repo):
        repo.write("caf\u00e9")
        assert repo.digest("caf\u00e9") == repo.digest_of("caf\u00e9")
        assert repo.looked_up == ["caf\u00e9"]

    def test_a_missing_base_object_keeps_the_full_lookup(self, repo):
        sha = _git(repo.root, "rev-parse", f"{repo.base}:docs/plans/approved/edited.yaml")
        (repo.root / ".git/objects" / sha[:2] / sha[2:]).unlink()
        assert repo.digest("edited") == repo.digest_of("edited")
        assert repo.looked_up == ["edited"]
        assert repo.digest("kept") is None
        assert repo.looked_up == ["edited"]

    @pytest.mark.parametrize("command", ["diff", "ls-files", "cat-file"])
    def test_a_failed_read_keeps_the_full_lookup(self, repo, monkeypatch, command):
        module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
        real_run = module._common.run

        def failing(cmd, **kwargs):
            result = real_run(cmd, **kwargs)
            if cmd[1] == command:
                result.returncode = 1
            return result

        monkeypatch.setattr(module._common, "run", failing)
        assert repo.digest("kept") is None
        assert repo.looked_up == ["kept"]

    @pytest.mark.parametrize("raises", [False, True])
    def test_no_read_is_held_after_the_run(self, repo, monkeypatch, raises):
        module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
        sidecar_reads = importlib.import_module("scripts.checks.roadmap._plan_sidecar_reads")
        plans = repo.root / "docs/plans"
        (plans / "PLAN-kept.yaml").write_text("x: 1\n", encoding="utf-8")
        held: list[bool] = []

        def spy(*args):
            held.append(sidecar_reads._held is not None)
            if raises:
                raise RuntimeError("boom")
            return set()

        monkeypatch.setattr(module._plan_category_verdicts, "changed_sidecar_slugs", spy)
        if raises:
            with pytest.raises(RuntimeError):
                module.validate_plan_documents([], plans_dir=plans)
        else:
            module.validate_plan_documents([], plans_dir=plans)
        assert held == [True]
        assert sidecar_reads._held is None
