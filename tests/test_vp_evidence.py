"""scripts/roadmap/vp_evidence.py: the pre-merge evidence set and the PR-body pending block (rec-5855)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.roadmap import vp_evidence
from scripts.roadmap.plan_document import PlanDocument
from scripts.roadmap.vp_evidence import (
    after_merge_steps,
    due_days_findings,
    exempt_rel,
    exemption_additions,
    main,
    parse_exempt,
    pending_block,
    pre_merge_post_deploy_steps,
    repo_due_days,
)
from tests.fixtures.plan_document_helpers import _mutate


def _step(n: int, phase: str, **extra: object) -> dict:
    return {"step": n, "phase": phase, "action": "a", "command": "echo ok", "expected": "ok", "fix_if": "f", **extra}


def _doc(tier: str, steps: list[dict]) -> PlanDocument:
    return PlanDocument.model_validate(_mutate(verification_tier=tier, verification_plan=steps))


_MARK = {"after_merge": True, "after_merge_reason": "runs only after merge"}


def test_all_after_merge_plan_needs_no_pre_merge_evidence() -> None:
    doc = _doc("V3", [_step(1, "pre-deploy"), _step(2, "post-deploy", **_MARK), _step(3, "post-deploy", **_MARK)])
    assert after_merge_steps(doc) == [2, 3]
    assert pre_merge_post_deploy_steps(doc) == []
    assert pending_block(doc) == "## Post-merge verification\nstep 2 | after_merge | pending\nstep 3 | after_merge | pending"
    assert pending_block(_doc("V3", [_step(1, "pre-deploy")])) == ""


def test_unmarked_post_deploy_step_still_needs_pre_merge_evidence() -> None:
    doc = _doc("V3", [_step(1, "pre-deploy"), _step(2, "post-deploy"), _step(3, "post-deploy", **_MARK)])
    assert pre_merge_post_deploy_steps(doc) == [2]
    assert pre_merge_post_deploy_steps(_doc("V2", [_step(1, "post-deploy", **_MARK)])) == []


def test_cli_prints_the_pending_block_and_refuses_an_invalid_plan(tmp_path: Path, capsys) -> None:
    data = _mutate(verification_tier="V3", verification_plan=[_step(1, "post-deploy", **_MARK)])
    good = tmp_path / f"PLAN-{data['slug']}.yaml"
    good.write_text(yaml.dump(data), encoding="utf-8")
    assert main(["--plan", str(good)]) == 0
    assert "step 1 | after_merge | pending" in capsys.readouterr().out

    bad_step = _step(1, "pre-deploy", **_MARK)
    bad = tmp_path / "bad" / good.name
    bad.parent.mkdir()
    bad.write_text(yaml.dump(_mutate(verification_plan=[bad_step])), encoding="utf-8")
    malformed = tmp_path / "malformed" / good.name
    malformed.parent.mkdir()
    malformed.write_text("slug: [unclosed\n", encoding="utf-8")
    mismatch = tmp_path / "PLAN-other-name.yaml"
    mismatch.write_text(yaml.dump(data), encoding="utf-8")
    for path in (bad, malformed, mismatch, tmp_path / "missing" / good.name):
        assert main(["--plan", str(path)]) == 2
    assert capsys.readouterr().err.count("error:") == 4


_DUE = {**_MARK, "after_merge_due_days": 7}


def _named(slug: str, steps: list[dict]) -> PlanDocument:
    return PlanDocument.model_validate(_mutate(slug=slug, plan_path=f"docs/plans/PLAN-{slug}.yaml", verification_plan=steps))


def _exempt_text(*pairs: tuple[str, int]) -> str:
    return yaml.dump({"exempt": [{"slug": s, "step": n} for s, n in pairs]})


def test_after_merge_step_without_due_days_is_a_finding_unless_exempt() -> None:
    docs = {"PLAN-a.yaml": _named("a", [_step(1, "post-deploy", **_MARK), _step(2, "post-deploy", **_DUE)])}
    found = due_days_findings(docs, (), {"PLAN-a.yaml"})
    assert found == ["PLAN-a.yaml: verification step 1 is after_merge but has no after_merge_due_days; add it (1 to 90)"]
    assert due_days_findings(docs, (("a", 1),), {"PLAN-a.yaml"}) == []


def test_stale_exemption_is_a_finding() -> None:
    docs = {"PLAN-a.yaml": _named("a", [_step(1, "post-deploy", **_DUE), _step(2, "pre-deploy")])}
    present = {"PLAN-a.yaml"}
    for pair in (("a", 1), ("a", 2), ("a", 9), ("gone", 1)):
        found = due_days_findings(docs, (pair,), present)
        assert found == [f"due_days_exempt.yaml: {pair[0]} step {pair[1]} is stale; remove it from due_days_exempt.yaml"]
    assert due_days_findings({}, (("a", 1),), present) == []


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)


def _repo(tmp_path: Path, base_files: dict[str, str]) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    base_files = {"README": "x", **base_files}
    for rel, text in base_files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _head_exempt(root: Path, text: str | None) -> None:
    path = root / exempt_rel()
    if text is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_an_added_exemption_is_refused(tmp_path: Path) -> None:
    root = _repo(tmp_path, {exempt_rel(): _exempt_text(("a", 1))})
    _head_exempt(root, _exempt_text(("a", 1), ("b", 2)))
    assert exemption_additions(root, "HEAD") == [
        "due_days_exempt.yaml may only shrink: b step 2 added; add after_merge_due_days to that plan instead"
    ]
    _head_exempt(root, _exempt_text(("a", 1)))
    assert exemption_additions(root, "HEAD") == []
    _head_exempt(root, _exempt_text())
    assert exemption_additions(root, "HEAD") == []


def test_introducing_change_adds_the_list_freely(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/x.py": "pass\n"})
    _head_exempt(root, _exempt_text(("a", 1)))
    assert exemption_additions(root, "HEAD") == []


def test_malformed_exempt_file_fails_closed_and_missing_means_no_pins(tmp_path: Path) -> None:
    bad_texts = [
        "exempt: [",
        "[]",
        "exempt: 3",
        "exempt: []\nextra: 1",
        "exempt: [{slug: a}]",
        "exempt: [{slug: '', step: 1}]",
        "exempt: [{slug: a, step: true}]",
        "exempt: [{slug: a, step: 1, more: 2}]",
        "exempt: [{slug: a, step: 1}, {slug: a, step: 1}]",
    ]
    for text in bad_texts:
        with pytest.raises(ValueError):
            parse_exempt(text)
    assert parse_exempt(_exempt_text(("a", 1))) == (("a", 1),)
    root = _repo(tmp_path, {exempt_rel(): _exempt_text(("a", 1))})
    _head_exempt(root, "exempt: [")
    assert exemption_additions(root, "HEAD")[0].startswith(exempt_rel())
    _head_exempt(root, None)
    assert exemption_additions(root, "HEAD") == []
    assert repo_due_days(root, "HEAD", {}, set(), real=True) == ([], [])


def test_unparseable_or_unreadable_base_fails_closed(tmp_path: Path) -> None:
    root = _repo(tmp_path, {exempt_rel(): "exempt: ["})
    _head_exempt(root, _exempt_text(("a", 1)))
    found = exemption_additions(root, "HEAD")
    assert len(found) == 1 and "Decision 245 cl.3" in found[0]
    shown_fail = subprocess.CompletedProcess([], 1, "", "boom")
    real_git = vp_evidence._git

    def fake(root_: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return shown_fail if args[0] == "show" else real_git(root_, *args)

    try:
        vp_evidence._git = fake
        found = exemption_additions(root, "HEAD")
    finally:
        vp_evidence._git = real_git
    assert len(found) == 1 and "git show at the base failed: boom" in found[0]


def test_moved_exempt_list_fails_closed(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"scripts/other.py": "NAME = 'due_days_exempt'\n"})
    _head_exempt(root, _exempt_text(("a", 1)))
    found = exemption_additions(root, "HEAD")
    assert len(found) == 1 and "a relocation needs its own plan" in found[0]
    found = exemption_additions(root, "no-such-ref")
    assert len(found) == 1 and "git grep for the exemption list at the base failed" in found[0]


def test_repo_due_days_real_and_seam_arms(tmp_path: Path) -> None:
    docs = {"PLAN-a.yaml": _named("a", [_step(1, "post-deploy", **_MARK)])}
    present = {"PLAN-a.yaml"}
    root = _repo(tmp_path, {exempt_rel(): _exempt_text(("a", 1))})
    assert repo_due_days(root, "HEAD", docs, present, real=True) == ([], [])
    errors, advisories = repo_due_days(root, None, docs, present, real=True)
    assert errors == [] and advisories == ["no merge base resolves, so due_days_exempt.yaml growth is unchecked (rec-5869)"]
    _head_exempt(root, "exempt: [")
    errors, advisories = repo_due_days(root, "HEAD", docs, present, real=True)
    assert len(errors) == 1 and advisories == []
    seam_errors, seam_advisories = repo_due_days(root, "HEAD", docs, present, real=False)
    assert len(seam_errors) == 1 and "has no after_merge_due_days" in seam_errors[0] and seam_advisories == []


def test_exempt_list_is_repository_only() -> None:
    from scripts.checks.contracts import release_table

    row = release_table.load().resolve(exempt_rel())
    assert row is not None and row.bucket == "repository_only"
