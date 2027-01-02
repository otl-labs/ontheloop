"""rec-5952: the scripts/session tools find their project through the path resolver, never their own file location."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from scripts.checks.hygiene import _repo_paths, validate_file_location_roots
from scripts.paths import contract_schema
from scripts.session import (
    decision_renumber,
    file_router,
    github_readiness,
    handoff_evidence,
    merge_overlap,
    merge_scout_inputs,
    merge_step,
    metrics,
    postflight,
    telemetry_facts,
    workflow_dispatcher_probe,
)
from tests.fixtures.project_root import fixture_project  # noqa: F401

_CHECKOUT = Path(__file__).resolve().parents[2]
_DELETED: dict[Any, tuple[str, ...]] = {
    decision_renumber: ("LIVE", "ARCHIVE", "CORPUS"),
    file_router: ("_DEFAULT_ROUTER",),
    github_readiness: ("ROOT",),
    handoff_evidence: ("GIT_OPS_PATH",),
    merge_overlap: ("ROOT",),
    merge_scout_inputs: ("ROOT", "TREE_FILES", "PLAN_PATH_RE"),
    merge_step: ("ROOT",),
    metrics: ("ROOT", "METRICS_LOG", "PREFLIGHT_REPORT"),
    postflight: ("_ROOT",),
    telemetry_facts: ("ROOT",),
    workflow_dispatcher_probe: ("_REPO_ROOT",),
}


@pytest.fixture
def outside(fixture_project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:  # noqa: F811
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return fixture_project


def test_session_modules_hold_zero_sites() -> None:
    listed = subprocess.run(
        ["git", "ls-files", "--", "scripts/session/*.py"], cwd=_CHECKOUT, capture_output=True, text=True, check=True
    ).stdout.split()
    assert len(listed) > 20
    texts = {rel: (_CHECKOUT / rel).read_text(encoding="utf-8") for rel in listed}
    roots = {rel: found for rel, text in texts.items() if any(found := validate_file_location_roots.root_sites(text))}
    assert roots == {}
    gated = [
        (module, site)
        for module, site, excused in _repo_paths._all_sites(_CHECKOUT)
        if module in texts and site.gated and not excused
    ]
    assert gated == []


def test_no_file_location_root_in_session_and_preflight() -> None:
    """rec-5576: the three sibling areas hold no module-location root between them."""
    areas = ("scripts/session/*.py", "scripts/preflight/**/*.py", "scripts/postflight/**/*.py")
    matched = {area: sorted(_CHECKOUT.glob(area)) for area in areas}
    assert [area for area, files in matched.items() if not files] == []
    roots = {
        path.relative_to(_CHECKOUT).as_posix(): sites
        for files in matched.values()
        for path in files
        if (sites := validate_file_location_roots.root_sites(path.read_text(encoding="utf-8"))[0])
    }
    assert roots == {}


def test_deleted_location_constants_absent() -> None:
    assert [(m.__name__, n) for m, names in _DELETED.items() for n in names if hasattr(m, n)] == []


def test_cli_root_defaults_follow_the_project(outside: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Path] = {}

    def overlap(root: Path, head: str, base: str) -> merge_overlap.Verdict:
        seen["overlap"] = root
        return merge_overlap.Verdict(merge_overlap.CLEAR)

    def judge(root: Path, *_: object) -> merge_scout_inputs.Verdict:
        seen["scout"] = root
        return merge_scout_inputs.Verdict(merge_scout_inputs.CLEAR)

    def step(args: Any) -> int:
        seen["step"] = args.root
        return 0

    monkeypatch.setattr(merge_overlap, "overlap", overlap)
    monkeypatch.setattr(merge_step, "cmd_readback", step)
    assert merge_overlap.main(["check", "--head", "x"]) == 0
    assert merge_scout_inputs.main(["--head-ref", "h", "--base-ref", "b", "--merge-base", "m"], run=judge) == 0
    assert merge_step.main(["readback", "--slug", "s", "--sha", "x"]) == 0
    assert seen == {"overlap": outside, "scout": outside, "step": outside}


def test_file_router_default_reads_the_project_router(outside: Path, capsys: pytest.CaptureFixture[str]) -> None:
    router = outside / "docs/contracts/file-router.yaml"
    router.parent.mkdir(parents=True)
    router.write_text(
        "routes:\n  - {topic: zz-planted-topic, targets: [zz/planted.md], description: planted}\n", encoding="utf-8"
    )
    assert file_router.main(["zz-planted-topic"]) == 0
    assert "zz/planted.md" in capsys.readouterr().out


def test_github_probes_run_at_the_project_root(outside: Path, tmp_path: Path) -> None:
    done = MagicMock(returncode=0, stdout="work\n", stderr="")
    token = tmp_path / ".config/gh-mcp/token"
    binary = outside / "bin/github-mcp-server"
    for path in (token, binary):
        path.parent.mkdir(parents=True)
        path.touch()
    with (
        patch.object(github_readiness.subprocess, "run", return_value=done) as run,
        patch.object(github_readiness, "_authenticated_read", return_value=("pass", "")),
        patch("pathlib.Path.home", return_value=tmp_path),
    ):
        report = github_readiness.probe()
    assert {call.kwargs["cwd"] for call in run.call_args_list} == {outside}
    assert "pass" in {row["status"] for name, row in report.items() if "runtime" in name}


def test_dispatcher_probe_reads_the_project_region_and_cwd(outside: Path) -> None:
    settings = next(outside.glob("*/project.yaml"))
    settings.write_text('schema_version: 1\nclouds:\n  aws:\n    region: "zz-planted-1"\n', encoding="utf-8")
    assert workflow_dispatcher_probe._region() == "zz-planted-1"
    done = MagicMock(returncode=0, stdout="{}\n")
    with patch.object(workflow_dispatcher_probe.subprocess, "run", return_value=done) as run:
        workflow_dispatcher_probe._run_child("o/r", 1, "t", None)
    assert run.call_args.kwargs["cwd"] == outside


def test_telemetry_facts_reads_the_lexicon_of_its_root(outside: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no root given, the lexicon is the release's own, whatever the project holds under the same name (Decision 301)."""
    other = tmp_path / "other"
    for root, term in ((outside, "project"), (other, "explicit")):
        lexicon = root / "docs/contracts/telemetry-lexicon.yaml"
        lexicon.parent.mkdir(parents=True)
        lexicon.write_text(f"planted: {term}\n", encoding="utf-8")
    seen: list[tuple[Path | None, Any]] = []
    monkeypatch.setattr(telemetry_facts, "project", lambda root, lexicon: seen.append((root, lexicon)) or [])
    assert (telemetry_facts.main(["zz"]), telemetry_facts.main(["zz"], root=other)) == (1, 1)
    shipped = yaml.safe_load(contract_schema("telemetry-lexicon.yaml").read_text(encoding="utf-8"))
    assert seen == [(None, shipped), (other, {"planted": "explicit"})]
