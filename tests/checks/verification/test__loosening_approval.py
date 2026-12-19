"""Mirror test for scripts/checks/verification/_loosening_approval.py (rec-6252)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.checks.verification import _loosening_approval as mod
from scripts.checks.verification.validate_weakening_candidates import Candidate
from scripts.roadmap import approved_text_provenance as prov

_PLAN = "docs/plans/PLAN-x.yaml"
_SLUG = "x-loosening-1-step-8"
_CITE = f"docs/plans/approved/{_SLUG}.yaml"
_BEFORE = "- step: 8\n  action: run it\n"
_AFTER = "- step: 8\n  action: run it\n  after_merge: true\n"
_HEAD_PLAN = "verification_plan:\n  - step: 8\n    action: run it\n    after_merge: true\n"


def _cand(step: str = "8", category: str = "plan-step-loosened", node: str | None = None) -> Candidate:
    return Candidate(category, _PLAN, node or f"step-{step}", "deferred after merge")


def _sidecar(blocks: list[dict] | None = None, slug: str = _SLUG) -> str:
    default = [{"id": "b1", "file": _PLAN, "before": _BEFORE, "after": _AFTER}]
    return yaml.safe_dump({"schema_version": 1, "slug": slug, "tldr": "t", "blocks": blocks or default})


def _tree(tmp_path: Path, sidecar: str | None = None, plan: str = _HEAD_PLAN, slug: str = _SLUG) -> Path:
    (tmp_path / "docs/plans/approved").mkdir(parents=True)
    (tmp_path / _PLAN).write_text(plan, encoding="utf-8")
    (tmp_path / f"docs/plans/approved/{slug}.yaml").write_text(sidecar or _sidecar(slug=slug), encoding="utf-8")
    return tmp_path


def _verdict(monkeypatch: pytest.MonkeyPatch, verdict: prov.Verdict | None, mode: str) -> list[str]:
    calls: list[str] = []

    def fake(slug, sidecar, root, in_push, deadline, **kwargs):  # noqa: ANN001, ANN003
        calls.append(slug)
        return verdict, mode, None

    monkeypatch.setattr(mod.approved_text_github, "resolve", fake)
    return calls


def _resolve(root: Path, cite: str = _CITE, cand: Candidate | None = None, added=None, in_push: bool = False):  # noqa: ANN001
    return mod.loosening_cite_resolves(
        cite, cand or _cand(), root, None, {_CITE} if added is None else added, in_push, prov.Deadline(30)
    )


class TestLooseningCiteResolves:
    def test_approved_resolves(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED, "run 1"), prov.ENFORCE)
        assert _resolve(_tree(tmp_path)) == (True, "")

    def test_grandfathered_resolves(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.GRANDFATHERED, "at abc"), prov.ENFORCE)
        assert _resolve(_tree(tmp_path)) == (True, "")

    def test_missing_in_enforce_mode_refuses_with_dispatch_inputs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.MISSING, "no run"), prov.ENFORCE)
        ok, note = _resolve(_tree(tmp_path))
        assert not ok
        assert "approval MISSING (no run)" in note
        assert f"slug={_SLUG}" in note and "digest=" in note and "fingerprint=" in note and "sha=" in note

    def test_unverified_in_enforce_mode_refuses_without_dispatch_inputs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.UNVERIFIED, "api down"), prov.ENFORCE)
        ok, note = _resolve(_tree(tmp_path))
        assert not ok and note == "approval UNVERIFIED (api down)"

    def test_missing_in_advisory_mode_resolves_with_an_advisory_note(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.MISSING, "no run"), prov.ADVISORY)
        assert _resolve(_tree(tmp_path)) == (True, "ADVISORY: approval MISSING (no run)")

    def test_push_skips_the_lookup(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, None, prov.SKIP)
        assert _resolve(_tree(tmp_path), in_push=True) == (True, "approval lookup skipped (push)")

    def test_lookup_is_memoised_per_slug_and_deadline(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        root, deadline = _tree(tmp_path), prov.Deadline(30)
        for _ in range(2):
            assert mod.loosening_cite_resolves(_CITE, _cand(), root, None, {_CITE}, False, deadline) == (True, "")
        assert calls == [_SLUG]

    @pytest.mark.parametrize(
        ("cite", "cand", "added", "fragment"),
        [
            ("docs/plans/approved/X_y.yaml", None, None, "not docs/plans/approved/<slug>.yaml"),
            (_CITE, _cand(category="assertion-removed"), None, "plan-step-loosened candidate only"),
            (_CITE, _cand(node="plan"), None, "fix the plan YAML"),
            ("docs/plans/approved/x.yaml", None, {"docs/plans/approved/x.yaml"}, "plan's own build sidecar"),
            ("docs/plans/approved/x-loosening-1.yaml", None, {"docs/plans/approved/x-loosening-1.yaml"}, "-step-<S>"),
            (_CITE, _cand("7"), None, "naming step 7"),
            (_CITE, None, set(), "not added in this diff"),
        ],
    )
    def test_shape_refusals(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cite, cand, added, fragment) -> None:  # noqa: ANN001
        calls = _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        ok, note = _resolve(_tree(tmp_path), cite=cite, cand=cand, added=added)
        assert not ok and fragment in note
        assert calls == []

    def test_unparseable_and_missing_sidecar_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        ok, note = _resolve(_tree(tmp_path, sidecar="not: [valid"))
        assert not ok and "does not parse" in note
        (tmp_path / _CITE).unlink()
        ok, note = _resolve(tmp_path)
        assert not ok and "does not parse" in note

    def test_block_for_another_file_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        other = [{"id": "b1", "file": "docs/plans/PLAN-y.yaml", "before": _BEFORE, "after": _AFTER}]
        ok, note = _resolve(_tree(tmp_path, sidecar=_sidecar(other)))
        assert not ok and "binds" in note

    def test_block_quoting_only_verification_step_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        blocks = [{"id": "b1", "file": _PLAN, "before": "verification_step: 8\n", "after": "verification_step: 8\nx: 1\n"}]
        ok, note = _resolve(_tree(tmp_path, sidecar=_sidecar(blocks)))
        assert not ok and "quotes step 8" in note

    def test_sidecar_quoting_step_7_refused_for_step_8(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        blocks = [{"id": "b1", "file": _PLAN, "before": "- step: 7\n", "after": "- step: 7\n  after_merge: true\n"}]
        ok, note = _resolve(_tree(tmp_path, sidecar=_sidecar(blocks)))
        assert not ok and "quotes step 8" in note

    def test_slug_naming_step_7_refused_when_context_quotes_step_8(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        slug = "x-loosening-1-step-7"
        cite = f"docs/plans/approved/{slug}.yaml"
        root = _tree(tmp_path, slug=slug)
        ok, note = _resolve(root, cite=cite, added={cite})
        assert not ok and "naming step 8" in note

    def test_after_words_missing_from_head_plan_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        ok, note = _resolve(_tree(tmp_path, plan="verification_plan:\n  - step: 8\n"))
        assert not ok and "after words are not in the head" in note

    def test_quoted_step_id_is_matched(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _verdict(monkeypatch, prov.Verdict(prov.APPROVED), prov.ENFORCE)
        quoted = [{"id": "b1", "file": _PLAN, "before": '- step: "8"\n', "after": '- step: "8"\n  after_merge: true\n'}]
        plan = 'verification_plan:\n  - step: "8"\n    after_merge: true\n'
        assert _resolve(_tree(tmp_path, sidecar=_sidecar(quoted), plan=plan)) == (True, "")

    def test_flow_mapping_step_line_is_matched(self) -> None:
        assert mod._quotes_step("- {step: 8, phase: x}", "8")
        assert not mod._quotes_step("- {step: 80, phase: x}", "8")

    def test_head_ref_reads_through_git(self, tmp_path: Path) -> None:
        import subprocess  # noqa: PLC0415

        (tmp_path / "f.txt").write_text("hello", encoding="utf-8")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "m"]):
            subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
        assert mod._read_at(tmp_path, "HEAD", "f.txt") == "hello"
        assert mod._read_at(tmp_path, "HEAD", "missing.txt") is None
        assert mod._read_at(tmp_path, None, "missing.txt") is None
