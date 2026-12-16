"""Real-git gate tests for plan-step-loosened candidates (rec-6252)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.verification import _loosening_approval
from scripts.checks.verification.validate_weakening_dispositions import _read_file, _read_file_at_ref, run_check
from scripts.roadmap import approved_text_provenance as prov
from tests.fixtures.weakening_dispositions_repo import commit_all, init_repo, write

_REPO = Path(__file__).resolve().parents[3]
_PLAN = "docs/plans/PLAN-x.yaml"
_SLUG = "x-loosening-1-step-7"
_CITE = f"docs/plans/approved/{_SLUG}.yaml"
_KEY = f"[plan-step-loosened] {_PLAN}::step-7"
_BASE = {"verification_plan": [{"step": 7, "action": "run"}], "acceptance_criteria": ["a"]}


def _plan(entries: list[dict] | None = None, deferred: bool = True) -> str:
    step = {"step": 7, "action": "run", **({"after_merge": True} if deferred else {})}
    doc = {**_BASE, "verification_plan": [step], "weakening_dispositions": entries or []}
    return yaml.safe_dump(doc, sort_keys=False)


def _sidecar() -> str:
    block = {
        "id": "b1",
        "file": _PLAN,
        "before": "- step: 7\n  action: run\n",
        "after": "- step: 7\n  action: run\n  after_merge: true\n",
    }
    return yaml.safe_dump({"schema_version": 1, "slug": _SLUG, "tldr": "t", "blocks": [block]})


def _entry(cite: str = _CITE) -> list[dict]:
    return [{"candidate": _KEY, "disposition": "planned-change", "cite": cite}]


def _gate(root: Path, base: str, monkeypatch: pytest.MonkeyPatch, kind: str | None = prov.APPROVED) -> list[str]:
    verdict = None if kind is None else prov.Verdict(kind, "d")
    monkeypatch.setattr(_loosening_approval.approved_text_github, "resolve", lambda *a, **k: (verdict, prov.ENFORCE, None))
    changed = [("M", _PLAN)] + [("??", p) for p in ("docs/plans/approved/" + f for f in _untracked(root))]
    failed: list[str] = []
    run_check(
        failed,
        root=root,
        base=base,
        status_changed=changed,
        read_base=lambda p: _read_file_at_ref(root, base, p),
        read_head=lambda p: _read_file(root, p),
        in_push=False,
    )
    return failed


def _untracked(root: Path) -> list[str]:
    import subprocess  # noqa: PLC0415

    out = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "docs/plans/approved"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return [Path(line).name for line in out.splitlines()]


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    return root, init_repo(root, {_PLAN: _plan(deferred=False)})


class TestPlanStepLoosenedGate:
    def test_plan_only_deferral_fails_with_the_remedy_line(
        self, repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, base = repo
        write(root, _PLAN, _plan())
        failed = _gate(root, base, monkeypatch)
        assert len(failed) == 1 and _KEY in failed[0] and "approved-text-approval.yml" in failed[0]

    def test_recorded_amendment_sidecar_with_approved_lookup_passes(
        self, repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, base = repo
        write(root, _PLAN, _plan(_entry()))
        write(root, _CITE, _sidecar())
        assert _gate(root, base, monkeypatch) == []

    def test_missing_lookup_in_pull_request_mode_fails(self, repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch) -> None:
        root, base = repo
        write(root, _PLAN, _plan(_entry()))
        write(root, _CITE, _sidecar())
        failed = _gate(root, base, monkeypatch, kind=prov.MISSING)
        assert len(failed) == 1 and "approval MISSING" in failed[0]

    def test_acceptance_criteria_cite_does_not_clear_the_candidate(
        self, repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, base = repo
        write(root, _PLAN, _plan(_entry("acceptance_criteria[0]")))
        failed = _gate(root, base, monkeypatch)
        assert len(failed) == 1 and "does not resolve" in failed[0]

    def test_sidecar_added_by_an_earlier_pr_does_not_clear_a_later_loosening(
        self, repo: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root, _base = repo
        write(root, _CITE, _sidecar())
        later_base = commit_all(root, "earlier amendment sidecar")
        write(root, _PLAN, _plan(_entry()))
        failed = _gate(root, later_base, monkeypatch)
        assert len(failed) == 1 and "not added in this diff" in failed[0]

    def test_contract_planned_change_names_amendment_sidecar(self) -> None:
        contract = yaml.safe_load((_REPO / "docs/contracts/implement-scope-boundary.yaml").read_text(encoding="utf-8"))
        text = contract["invariants"]["content"]["review_dispositions"]["planned-change"]
        assert "docs/plans/approved/" in text and "plan-step-loosened" in text
