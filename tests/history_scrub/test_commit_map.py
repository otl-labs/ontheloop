"""scripts/history_scrub/commit_map.py: the reader, build and CLI, and rec-5843's acceptance over every routed consumer.

Every repository here is built by tests/fixtures/rewritten_repo.py (never the real clone): a rules-only rewrite whose old
SHAs no longer resolve, with the map committed at the fixture's origin/main.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from scripts.checks.decisions import append_only_census as census_mod
from scripts.checks.deps import fast_tier_harness as harness
from scripts.checks.roadmap import _plan_sidecar_approval as plan_seam
from scripts.checks.verification import validate_merge_step as merge_seam
from scripts.ci import deploy_gate as dg
from scripts.ci import last_green as lg
from scripts.ci import persona_image_pin as pip
from scripts.ci import registry_record as rr_record
from scripts.convergence_health import code_drift, record
from scripts.ducklake_smoke import lambda_telemetry_golden_gates as golden
from scripts.history_scrub import commit_map as cm
from scripts.ops_portal import ci_rca_lifecycle as lifecycle
from scripts.roadmap import approved_text_github as atg
from scripts.roadmap import approved_text_provenance as prov
from scripts.roadmap import approved_words
from src.persona_hosts.image_pin import ImagePin
from tests.fixtures import merge_step_repos as fx
from tests.fixtures import rewritten_repo as rr

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ci" / "telemetry_content_deploy.sh"
SLUG = "demo"
SIDECAR = fx.sidecar_text(SLUG, [{"id": "b1", "file": "doc.md", "before": "a", "after": "b"}])


def _run_git(root: Path) -> Callable[[list[str]], str]:
    def runner(cmd: list[str]) -> str:
        return subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    return runner


@pytest.fixture
def repo(tmp_path: Path) -> rr.Rewritten:
    return rr.build(tmp_path / "r")


def _last_green(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    def outcome(sha: str) -> Any:
        api = rr.CiRuns()
        api.green(sha, r.tree(r.new[-1]))
        return lg.last_green_sha(api, dg.Git(str(r.root)))

    return outcome(r.old[-1]), outcome(r.new[-1])


def _deploy_gate_runs(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    def outcome(sha: str) -> Any:
        api = rr.CiRuns()
        api.green(sha, r.tree(r.new[-1]))
        return dg.newest_green_sha(api, dg.Git(str(r.root)))

    return outcome(r.old[-1]), outcome(r.new[-1])


def _deploy_gate_records(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.delenv("GITHUB_ACTIONS", raising=False)
    mp.setenv("GITHUB_OUTPUT", str(tmp_path / "out.txt"))

    def outcome(sha: str) -> Any:
        (tmp_path / "out.txt").write_text("", encoding="utf-8")
        api = rr.CiRuns()
        api.green(r.new[-1], r.tree(r.new[-1]))
        manifest = tmp_path / "manifest.json"
        rc = dg.resolve(
            "ducklake", False, str(manifest), api, dg.Git(str(r.root)), lambda c, f: sha, (["fn"], ("src",)), lambda c, f: {}
        )
        return rc, json.loads(manifest.read_text(encoding="utf-8"))["reason"], (tmp_path / "out.txt").read_text()

    return outcome(r.old[-1]), outcome(r.new[-1])


def summary(r: rr.Rewritten, record_sha: str) -> subprocess.CompletedProcess[str]:
    config = r.root / "src/lambdas/ducklake_telemetry_content_reader/deploy_config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"layers": []}), encoding="utf-8")
    (r.root / "paths.txt").write_text("src\n", encoding="utf-8")
    env = {
        **os.environ,
        "PROTECTIVE_PATHS_FILE": "paths.txt",
        "BUNDLE_PATHS_FILE": "paths.txt",
        "GATE_SHA": "HEAD",
        "HEAD_SHA": r.head,
        "RECORD_SHA": record_sha,
        "RUN_URL": "https://example.invalid/run/1",
        "CONTENT_SHA256": "0" * 64,
        "GITHUB_STEP_SUMMARY": str(r.root / "summary.md"),
    }
    return subprocess.run(["bash", str(SCRIPT), "summary"], cwd=r.root, env=env, capture_output=True, text=True)


def _telemetry_content_first_base(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    rr.publish(r, {"ddb28a40" + "0" * 32: r.new[0]})

    def outcome(record_sha: str) -> Any:
        done = summary(r, record_sha)
        text = (r.root / "summary.md").read_text(encoding="utf-8") if done.returncode == 0 else done.stdout
        (r.root / "summary.md").unlink(missing_ok=True)
        return done.returncode, text[text.find("### Every bundled commit going out") :]

    return outcome(""), outcome(r.new[0])


_D = "## Decision {n}: D{n} (Decided)\n\n**Status:** Decided\n**Date:** 2026-01-01\n\n**Decision:**\nRuling {n}, {w}.\n\n---\n"


def _note(merge: str) -> str:
    return f"> **Update (2026-11-19, rec-1):** Merge {merge[:8]} rewrote this entry in place; the shortened text stands.\n"


CENSUS_STEPS = (
    rr.Step(
        "anchor",
        {
            "settings.txt": "account={token}\n",
            "docs/DECISIONS.md": _D.format(n=1, w="a") + _D.format(n=2, w="b"),
            "docs/DECISIONS_ARCHIVE.md": "",
        },
    ),
    rr.Step("rewrite two (#7)", {"settings.txt": None, "docs/DECISIONS.md": _D.format(n=1, w="a") + _D.format(n=2, w="B")}),
    rr.Step("annotate", {"docs/DECISIONS.md": lambda shas: _D.format(n=1, w="a") + _D.format(n=2, w="B") + _note(shas[1])}),
)


def _census(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    ledger = r.root / "config" / "agent" / "decision_census.yaml"

    def outcome(anchor: str, merge: str) -> Any:
        mp.setattr(census_mod, "ANCHOR", anchor)
        mp.setattr(census_mod, "SELF_TEST_FIXTURE", (merge, (2,)))
        ledger.unlink(missing_ok=True)
        digest = census_mod.census(r.root).findings[0].digest
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(f"acknowledged:\n  - {{merge: {merge}, decision: 2, digest: {digest}}}\n", encoding="utf-8")
        return census_mod.render(census_mod.census(r.root))[-1]

    return outcome(r.old[0], r.old[1]), outcome(r.new[0], r.new[1])


SIDECAR_STEPS = (
    rr.Step("init", {"README.md": "hello\n"}),
    rr.Step("sidecar", {"settings.txt": "account={token}\n", f"docs/plans/approved/{SLUG}.yaml": SIDECAR}),
    rr.Step("tip", {"settings.txt": None}),
)


def _approved_text_grandfather(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.setenv("GITHUB_EVENT_NAME", "pull_request")
    mp.setattr(atg, "http_get", lambda url, tok, timeout: {"workflow_runs": []})
    sidecar = approved_words.parse_sidecar(SIDECAR)

    def outcome(ref: str) -> Any:
        mp.setattr(prov, "GRANDFATHER_REF", ref)
        return merge_seam._sidecar_provenance(SLUG, sidecar, r.root, False, prov.Deadline(30))

    return outcome(r.old[1]), outcome(r.new[1])


def _approved_text_approval_run(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.setenv("GITHUB_EVENT_NAME", "pull_request")
    mp.setattr(prov, "GRANDFATHER_REF", r.new[0])
    title = atg.run_title(SLUG, approved_words.approved_digest(approved_words.parse_sidecar(SIDECAR)))

    def outcome(head: str) -> Any:
        mp.setattr(atg, "http_get", rr.approval_http(head, title))
        return plan_seam.sidecar_provenance(SLUG, r.root, False, prov.Deadline(30))

    return outcome(r.old[1]), outcome(r.new[1])


def _persona_image_pin(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    def pin(source: str, digest: str) -> ImagePin:
        return ImagePin("ghcr.io/o/i", digest, source, "Dockerfile", (), (), ())

    def outcome(previous: str, label: str) -> Any:
        def reader(image: str, digest: str, token: str | None = None) -> rr_record.ImageRecord:
            return rr_record.ImageRecord(digest, label)

        try:
            pip.check_rules(pin(r.new[-1], "sha256:b"), pin(previous, "sha256:a"), "origin/main", r.root, reader=reader)
        except pip.PinError as exc:
            return exc.rule
        return "ok"

    return outcome(r.old[1], r.old[-1]), outcome(r.new[1], r.new[-1])


def _code_drift(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.chdir(r.root)

    def outcome(sha: str) -> Any:
        return code_drift._stale_functions(["fn"], lambda fn: rr.record(sha), _run_git(r.root), ("src",), lambda: r.new[-1])

    return outcome(r.old[-1]), outcome(r.new[-1])


def _convergence_record(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.chdir(r.root)
    return (
        record.count_unapplied_tf_commits(r.old[-2], git_runner=_run_git(r.root)),
        record.count_unapplied_tf_commits(r.new[-2], git_runner=_run_git(r.root)),
    )


def _ci_rca_lifecycle(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    def outcome(failing: str, fixed: str) -> Any:
        head = lifecycle.ChainRecord("rec-1", "closed", fixed, "2026-01-01")
        return lifecycle.classify_closed_head(failing, head, cwd=str(r.root))

    return outcome(r.old[1], r.old[-1]), outcome(r.new[1], r.new[-1])


def _golden_gates(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    mp.setattr(golden, "ROOT", r.root)
    return golden._git_unchanged(r.old[-1], ["src"]), golden._git_unchanged(r.new[-1], ["src"])


def _fast_tier_harness(r: rr.Rewritten, tmp_path: Path, mp: pytest.MonkeyPatch) -> tuple[Any, Any]:
    text = rr.git(r.root, "diff", "--name-status", "--no-renames", r.new[1], r.new[2]) + "\n"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()

    def outcome(parent: str, merge: str) -> Any:
        case = harness.CorpusCase("c1", 1, parent, merge, digest, ("src/app.py",))
        return harness.historical_diff(r.root, case)

    return outcome(r.old[1], r.old[2]), outcome(r.new[1], r.new[2])


CONSUMERS: dict[str, tuple[Callable[..., tuple[Any, Any]], tuple[rr.Step, ...]]] = {
    "last_green": (_last_green, rr.DEFAULT_STEPS),
    "deploy_gate_runs": (_deploy_gate_runs, rr.DEFAULT_STEPS),
    "deploy_gate_records": (_deploy_gate_records, rr.DEFAULT_STEPS),
    "telemetry_content_first_base": (_telemetry_content_first_base, rr.DEFAULT_STEPS),
    "census": (_census, CENSUS_STEPS),
    "approved_text_grandfather": (_approved_text_grandfather, SIDECAR_STEPS),
    "approved_text_approval_run": (_approved_text_approval_run, SIDECAR_STEPS),
    "persona_image_pin": (_persona_image_pin, rr.DEFAULT_STEPS),
    "code_drift": (_code_drift, rr.DEFAULT_STEPS),
    "convergence_record": (_convergence_record, rr.DEFAULT_STEPS),
    "ci_rca_lifecycle": (_ci_rca_lifecycle, rr.DEFAULT_STEPS),
    "golden_gates": (_golden_gates, rr.DEFAULT_STEPS),
    "fast_tier_harness": (_fast_tier_harness, rr.DEFAULT_STEPS),
}


@pytest.mark.parametrize("consumer", list(CONSUMERS))
def test_every_sha_consumer_resolves_a_rewritten_sha_through_the_map(
    consumer: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case, steps = CONSUMERS[consumer]
    built = rr.build(tmp_path / "r", steps)
    assert not built.resolves(built.old[-1])
    old_outcome, new_outcome = case(built, tmp_path, monkeypatch)
    assert old_outcome == new_outcome
    assert new_outcome not in (None, False, 0, [], "regression")


def test_absent_map_is_identity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    built = rr.build(tmp_path / "r", publish_map=False)
    mapping = cm.load(built.root)
    assert [mapping.new_for(sha) for sha in built.old] == list(built.old)
    assert mapping.aliases(built.new[-1]) == (built.new[-1],)
    assert mapping.new_for("origin/main") == "origin/main" and mapping.old_for("HEAD") == "HEAD"
    assert capsys.readouterr().err == ""


def test_unresolvable_ref_is_identity_and_warns_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    built = rr.build(tmp_path / "r")
    mapping = cm.load(built.root, "refs/remotes/nowhere/main")
    assert mapping.new_for(built.new[-1]) == built.new[-1]
    assert capsys.readouterr().err == ""
    assert [mapping.new_for(sha) for sha in built.old[1:]] == list(built.old[1:])
    assert mapping.new_for(built.old[1][:8]) == built.old[1][:8]
    assert capsys.readouterr().err == f"COMMIT_MAP UNAVAILABLE ref=refs/remotes/nowhere/main root={built.root}\n"


def test_new_for_old_for_and_aliases_round_trip(repo: rr.Rewritten) -> None:
    mapping = cm.load(repo.root)
    for old, new in repo.mapping.items():
        assert mapping.new_for(old) == new and mapping.old_for(new) == old
        assert mapping.aliases(new) == (new, old) and mapping.new_for(new) == new
    assert mapping.new_for(repo.old[0]) == repo.old[0] == repo.new[0]
    assert mapping.aliases(repo.head) == (repo.head,)


def test_unique_prefix_resolves_and_ambiguous_prefix_fails(repo: rr.Rewritten) -> None:
    old = repo.old[1]
    assert cm.load(repo.root).new_for(old[:7]) == repo.mapping[old]
    twin = old[:10] + ("0" if old[10] != "0" else "1") * 30
    rr.publish(repo, {twin: repo.head})
    mapping = cm.load(repo.root)
    assert mapping.new_for(old[:12]) == repo.mapping[old]
    with pytest.raises(cm.CommitMapError, match="matches more than one"):
        mapping.new_for(old[:9])


@pytest.mark.parametrize(
    "body, reason",
    [
        ("# not the banner\n", "line 1"),
        (f"{cm.BANNER}\nabc def\n", "line 2: not two"),
        (f"{cm.BANNER}\n{'A' * 40} {'b' * 40}\n", "line 2: not two"),
        (f"{cm.BANNER}\n{'a' * 40} {'a' * 40}\n", "identity row"),
        (f"{cm.BANNER}\n{'a' * 40} {'b' * 40}\n{'a' * 40} {'c' * 40}\n", "line 3: a duplicate"),
        (f"{cm.BANNER}\n{'a' * 40} {'b' * 40}\n{'c' * 40} {'b' * 40}\n", "line 3: a duplicate"),
    ],
)
def test_malformed_map_fails_loudly(repo: rr.Rewritten, body: str, reason: str) -> None:
    (repo.root / cm.MAP_PATH).write_text(body, encoding="utf-8")
    rr.git(repo.root, "commit", "-qam", "bad map")
    rr.git(repo.root, "update-ref", "refs/remotes/origin/main", "HEAD")
    with pytest.raises(cm.CommitMapError, match=reason):
        cm.load(repo.root).new_for(repo.old[1])


def test_build_keeps_only_rewritten_commits_reachable_from_branches(repo: rr.Rewritten, tmp_path: Path) -> None:
    gone = "e" * 40
    rows = [f"{old} {new}" for old, new in repo.mapping.items()] + [f"{repo.old[0]} {repo.old[0]}", f"{'d' * 40} {gone}"]
    source = tmp_path / "filter-repo-map"
    source.write_text("old" + " " * 38 + "new\n" + "\n".join(rows) + "\n", encoding="utf-8")
    out = tmp_path / "out" / "commit-map.txt"
    assert cm.main(["build", "--filter-repo-map", str(source), "--repo", str(repo.root), "--out", str(out)]) == 0
    assert cm.parse(out.read_text(encoding="utf-8"))[0] == repo.mapping
    source.write_text(source.read_text(encoding="utf-8") + f"{'f' * 40} {cm.ZERO}\n", encoding="utf-8")
    assert cm.main(["build", "--filter-repo-map", str(source), "--repo", str(repo.root), "--out", str(out)]) == 2
    source.write_text(f"{repo.old[1]} {repo.new[1]}\n", encoding="utf-8")
    assert cm.main(["build", "--filter-repo-map", str(source), "--repo", str(repo.root), "--out", str(out)]) == 2


def test_module_imports_only_stdlib() -> None:
    tree = ast.parse((REPO / "scripts/history_scrub/commit_map.py").read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names


def test_new_for_cli_prints_the_translation(repo: rr.Rewritten, capsys: pytest.CaptureFixture[str]) -> None:
    old, new = repo.old[1], repo.new[1]
    assert cm.main(["new-for", old, "--root", str(repo.root)]) == 0
    assert capsys.readouterr().out.strip() == new
    done = subprocess.run(
        [sys.executable, "-m", "scripts.history_scrub.commit_map", "new-for", old[:8]],
        cwd=repo.root,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and done.stdout.strip() == new
    rr.publish(repo, {old[:10] + "0" * 30: repo.head})
    assert cm.main(["new-for", old[:9], "--root", str(repo.root)]) == 2
    assert "COMMIT_MAP ERROR" in capsys.readouterr().err


def test_reads_the_map_at_origin_main_only(tmp_path: Path) -> None:
    built = rr.build(tmp_path / "r", publish_map=False)
    assert (built.root / cm.MAP_PATH).exists()
    assert cm.load(built.root).new_for(built.old[1]) == built.old[1]
    rr.git(built.root, "add", "-A")
    rr.git(built.root, "commit", "-qm", "map on HEAD only")
    assert cm.load(built.root).new_for(built.old[1]) == built.old[1]
    rr.git(built.root, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert cm.load(built.root).new_for(built.old[1]) == built.new[1]
    assert cm.load(built.root, "HEAD~1").new_for(built.old[1]) == built.old[1]


def test_rows_naming_live_commits_are_refused(repo: rr.Rewritten) -> None:
    rr.publish(repo, {repo.new[1]: repo.head})
    with pytest.raises(cm.CommitMapError, match="is reachable from origin/main"):
        cm.load(repo.root).new_for(repo.old[2])
    assert cm.translator(repo.root)("origin/main") == "origin/main"


def test_each_consumer_maps_a_map_error_to_its_own_failure_contract(
    repo: rr.Rewritten, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rr.publish(repo, {repo.new[1]: repo.head})
    monkeypatch.chdir(repo.root)
    monkeypatch.setattr(census_mod, "ANCHOR", repo.old[0])
    with pytest.raises(census_mod.CensusError, match="commit map unusable"):
        census_mod.census(repo.root)
    with pytest.raises(dg.GateError, match="commit map unusable"):
        dg.newest_green_sha(rr.CiRuns(), dg.Git(str(repo.root)))
    sidecar = approved_words.parse_sidecar(SIDECAR)
    verdict = prov.grandfather(SLUG, sidecar, repo.root, repo.old[1], cm.translator(repo.root))
    assert verdict is not None and verdict.kind == prov.UNVERIFIED and "commit map" in verdict.detail
    pin = ImagePin("ghcr.io/o/i", "sha256:b", repo.old[1], "Dockerfile", (), (), ())
    with pytest.raises(ValueError, match="reachable"):
        pip.check_rules(pin, None, "origin/main", repo.root)
    for call in (
        lambda: lg.full_tier_state(rr.CiRuns(), repo.new[1]),
        lambda: record.count_unapplied_tf_commits(repo.old[1]),
        lambda: lifecycle.classify_closed_head(
            repo.old[1], lifecycle.ChainRecord("r", "closed", repo.old[2], ""), str(repo.root)
        ),
        lambda: harness.historical_diff(repo.root, harness.CorpusCase("c", 1, repo.old[1], repo.old[2], "", ())),
    ):
        with pytest.raises(cm.CommitMapError):
            call()


def _loose(root: Path, sha: str) -> Path:
    return root / ".git" / "objects" / sha[:2] / sha[2:]


def test_a_history_the_reader_cannot_list_fails_loudly(repo: rr.Rewritten) -> None:
    head = rr.publish(repo, {os.urandom(20).hex(): os.urandom(20).hex()})
    top = rr.git(repo.root, "commit-tree", "-p", head, "-m", "top", f"{head}^{{tree}}")
    rr.git(repo.root, "update-ref", "refs/remotes/origin/main", top)
    _loose(repo.root, head).unlink()
    with pytest.raises(cm.CommitMapError, match="cannot list the commits reachable from origin/main"):
        cm.load(repo.root).new_for(repo.old[0])


def test_an_unreadable_map_blob_fails_loudly(repo: rr.Rewritten) -> None:
    head = rr.publish(repo, {os.urandom(20).hex(): os.urandom(20).hex()})
    _loose(repo.root, rr.git(repo.root, "rev-parse", f"{head}:{cm.MAP_PATH}")).unlink()
    with pytest.raises(cm.CommitMapError, match="unreadable"):
        cm.load(repo.root).new_for(repo.old[0])


def test_build_refuses_a_malformed_row_or_an_unlistable_repository(repo: rr.Rewritten, tmp_path: Path) -> None:
    source = rr.filter_repo_map(tmp_path / "filter-repo-map", {repo.old[1]: repo.new[1]})
    (tmp_path / "not-a-repository").mkdir()
    with pytest.raises(cm.CommitMapError, match="cannot list the commits reachable"):
        cm.build(source, tmp_path / "not-a-repository", tmp_path / "out.txt")
    source.write_text("old new\nnot a row\n", encoding="utf-8")
    with pytest.raises(cm.CommitMapError, match="line 2: not an '<old> <new>' row"):
        cm.build(source, repo.root, tmp_path / "out.txt")


def test_a_load_resolves_the_ref_once_whatever_the_row_count(repo: rr.Rewritten, monkeypatch: pytest.MonkeyPatch) -> None:
    rr.publish(repo, {os.urandom(20).hex(): os.urandom(20).hex() for _ in range(5)})
    calls: list[tuple[str, ...]] = []
    real = cm._git

    def counted(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return real(root, *args)

    monkeypatch.setattr(cm, "_git", counted)
    assert cm.load(repo.root).new_for(repo.old[1]) == repo.new[1]
    assert [args[0] for args in calls].count("rev-parse") == 1, "the live-row check resolved the ref once per row"
