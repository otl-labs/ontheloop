"""Mirror test for scripts/checks/misc/validate_capture_coverage.py (rec-6100)."""

from __future__ import annotations

import ast
import copy
import datetime as dt
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.misc import validate_capture_coverage as subject
from scripts.paths import role_rel, role_table
from scripts.personas import persona_index
from tests.fixtures.declared_testpaths import declare_source_roots
from tests.fixtures.source_registry import write_registry

TODAY = dt.date(2026, 12, 7)
REPO = Path(__file__).resolve().parents[3]
AGENTS = role_rel("agents")
LLM_JOB = {"jobs": {"run": {"steps": [{"run": "scripts/ci/claude_p_retry.sh out.json -- x"}]}}}
CAPTURED = {"state": "captured", "adapters": ["claude_code_transcript"]}
PENDING = {"state": "pending", "owner": "rec-1", "review_by": "2027-01-01"}
EXEMPT = {"state": "exempt", "decision": "238 cl.1", "withholds": "w", "bytes_at": "b"}
BASE: dict[str, Any] = {
    "hosts": ["github_actions", "local"],
    "transports": ["scripts.llm.client", "scripts.llm.litellm_transport"],
    "withheld_vocabulary": ["scripts/vocab.py"],
    "surfaces": [
        {
            "id": "a",
            "host": "github_actions",
            "agent": "ci_rca",
            "workflows": [{"workflow": ".github/workflows/a.yml", "job": "run"}],
            "capture": CAPTURED,
        }
    ],
}


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree(root: Path, agents: dict[str, Any] | None = None, files: dict[str, str] | None = None) -> Path:
    doc = copy.deepcopy(BASE) if agents is None else agents
    _write(root, AGENTS, yaml.safe_dump(doc))
    declare_source_roots(root)
    _write(root, ".github/workflows/a.yml", yaml.safe_dump(LLM_JOB))
    _write(
        root,
        "config/telemetry/capture.yaml",
        "ci_workflows:\n  - {workflow: .github/workflows/a.yml, agent: ci_rca, content_policy: full}\n",
    )
    _write(
        root,
        "config/persona_image.yaml",
        "consumers:\n  local_container: {status: built}\n  github_actions_shell: {status: built}\n",
    )
    ports = {
        "ports": [
            {"id": "persona_compute_host", "adapters": [{"id": "local_container"}, {"id": "github_actions_shell"}]},
            {"id": "session_capture", "adapters": [{"id": "claude_code_transcript"}, {"id": "litellm_events"}]},
        ]
    }
    _write(root, "docs/contracts/ports.yaml", yaml.safe_dump(ports))
    write_registry(root, [{"canonical_id": "ci_rca"}])
    _write(root, "docs/contracts/executor-personas.yaml", "personas:\n  - {persona: plan_critic}\n")
    _write(root, "docs/contracts/project-configuration.yaml", "settings: []\n")
    _write(root, "docs/DECISIONS.md", "## Decision 238: t (Decided)\n\n```yaml\nstatus: Decided\n```\n")
    for rel, text in (files or {}).items():
        _write(root, rel, text)
    return root


def _doc(**edits: Any) -> dict[str, Any]:
    doc = copy.deepcopy(BASE)
    doc.update(edits)
    return doc


def _row(**kw: Any) -> dict[str, Any]:
    return {"id": "r", "host": "local", **kw}


def _problems(root: Path) -> list[str]:
    return subject.coverage_problems(root, TODAY)


def _any(problems: list[str], *needles: str) -> bool:
    return any(all(n in p for n in needles) for p in problems)


WITHHELD_SRC = 'POLICY = "withheld"\n'
IMPORT_SRC = "from scripts.llm import client\n"


def test_clean_fixture_passes(tmp_path: Path) -> None:
    assert _problems(_tree(tmp_path)) == []


def test_withheld_site_without_exempt_row_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path, files={"scripts/rogue.py": WITHHELD_SRC})
    assert _any(_problems(root), "L4", "scripts/rogue.py", "no exempt or pending row")
    listed_on_captured = _doc(
        surfaces=BASE["surfaces"] + [_row(host="local", withheld_sites=["scripts/rogue.py"], capture=CAPTURED)]
    )
    root = _tree(tmp_path / "b", listed_on_captured)
    _write(root, "scripts/rogue.py", WITHHELD_SRC)
    assert _any(_problems(root), "L4", "captured")
    assert _any(_problems(root), "L4", "scripts/rogue.py", "no exempt or pending row")


def test_withheld_site_on_pending_or_exempt_row_passes(tmp_path: Path) -> None:
    for name, cap in (("p", PENDING), ("e", EXEMPT)):
        doc = _doc(surfaces=BASE["surfaces"] + [_row(withheld_sites=["scripts/rogue.py"], capture=cap)])
        root = _tree(tmp_path / name, doc)
        _write(root, "scripts/rogue.py", WITHHELD_SRC)
        assert _problems(root) == []


def test_missing_or_malformed_registry_fails_never_skipped(tmp_path: Path) -> None:
    root = _tree(tmp_path / "a")
    (root / AGENTS).unlink()
    assert _any(_problems(root), AGENTS)
    root = _tree(tmp_path / "b", {"hosts": [], "transports": [], "surfaces": []})
    assert _any(_problems(root), "withheld_vocabulary")
    _write(root, AGENTS, "- not a mapping\n")
    assert _any(_problems(root), "not a mapping")
    assert subject.exempt_call_sites(root) == set()


def test_superseded_exempt_decision_fails(tmp_path: Path) -> None:
    doc = _doc(surfaces=BASE["surfaces"] + [_row(capture=EXEMPT)])
    root = _tree(tmp_path, doc)
    _write(root, "docs/DECISIONS.md", "## Decision 238: t\n\n```yaml\nstatus: Superseded\n```\n")
    assert _any(_problems(root), "Decision 238 cl.1", "not Decided")
    _write(root, "docs/DECISIONS.md", "## Decision 9: t\n\n```yaml\nstatus: Decided\n```\n")
    assert _any(_problems(root), "no '## Decision N:' header")


def test_review_by_beyond_horizon_fails(tmp_path: Path) -> None:
    far = {**PENDING, "review_by": "2027-06-01"}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [_row(capture=far)]))
    assert _any(_problems(root), "days away")


def test_withheld_ci_workflows_entry_on_pending_row_passes(tmp_path: Path) -> None:
    doc = _doc(
        surfaces=BASE["surfaces"]
        + [_row(host="github_actions", workflows=[{"workflow": ".github/workflows/b.yml", "job": "run"}], capture=PENDING)]
    )
    root = _tree(tmp_path, doc)
    _write(root, ".github/workflows/b.yml", yaml.safe_dump(LLM_JOB))
    switch = (root / "config/telemetry/capture.yaml").read_text(encoding="utf-8")
    _write(
        root,
        "config/telemetry/capture.yaml",
        switch + "  - {workflow: .github/workflows/b.yml, agent: ci_rca, content_policy: withheld}\n",
    )
    assert _problems(root) == []


def test_withheld_in_vocabulary_file_passes(tmp_path: Path) -> None:
    assert _problems(_tree(tmp_path, files={"scripts/vocab.py": WITHHELD_SRC})) == []


def test_stale_withheld_site_fails(tmp_path: Path) -> None:
    doc = _doc(surfaces=BASE["surfaces"] + [_row(withheld_sites=["scripts/gone.py"], capture=PENDING)])
    assert _any(_problems(_tree(tmp_path, doc)), "L4", "stale", "scripts/gone.py")


def test_ci_workflows_withheld_entry_needs_exempt_or_pending_row(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    switch = (root / "config/telemetry/capture.yaml").read_text(encoding="utf-8")
    _write(
        root,
        "config/telemetry/capture.yaml",
        switch + "  - {workflow: .github/workflows/a.yml, agent: ci_rca, content_policy: withheld}\n",
    )
    assert _any(_problems(root), "L4", "capture.yaml", "withheld")


def test_unregistered_llm_workflow_step_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, ".github/workflows/new.yml", yaml.safe_dump(LLM_JOB))
    assert _any(_problems(root), "L2", "new.yml", "on no row")


def test_stale_workflow_anchor_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, ".github/workflows/a.yml", yaml.safe_dump({"jobs": {"run": {"steps": [{"run": "echo hi"}]}}}))
    assert _any(_problems(root), "L2", "stale")


def test_unregistered_transport_importer_fails(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        files={
            "scripts/mod_a.py": "import scripts.llm.client\n",
            "scripts/mod_b.py": "def f():\n    from scripts.llm import client\n",
            "scripts/mod_c.py": "def g():\n    from scripts.llm.litellm_transport import x\n",
        },
    )
    problems = _problems(root)
    for name in ("mod_a", "mod_b", "mod_c"):
        assert _any(problems, "L3", f"scripts/{name}.py", "on no row"), name


def test_tier_selection_importer_is_not_a_surface(tmp_path: Path) -> None:
    assert _problems(_tree(tmp_path, files={"scripts/tier.py": "from scripts.llm import tier_selection\n"})) == []


def test_stale_module_anchor_fails(tmp_path: Path) -> None:
    doc = _doc(surfaces=BASE["surfaces"] + [_row(modules=["scripts/gone.py"], capture=PENDING)])
    assert _any(_problems(_tree(tmp_path, doc)), "L3", "stale", "scripts/gone.py")


def test_exempt_row_needs_a_resolving_decision_clause(tmp_path: Path) -> None:
    bads = ({**EXEMPT, "decision": "238"}, {**EXEMPT, "withholds": ""}, {**EXEMPT, "bytes_at": " "})
    for i, bad in enumerate(bads):
        root = _tree(tmp_path / str(i), _doc(surfaces=BASE["surfaces"] + [_row(capture=bad)]))
        assert _any(_problems(root), "L1", "exempt")


def test_pending_row_needs_rec_owner_and_review_by(tmp_path: Path) -> None:
    for i, bad in enumerate(({**PENDING, "owner": "someone"}, {**PENDING, "review_by": "soon"})):
        root = _tree(tmp_path / str(i), _doc(surfaces=BASE["surfaces"] + [_row(capture=bad)]))
        assert _any(_problems(root), "L1", "pending")


def test_unknown_host_persona_host_agent_or_adapter_fails(tmp_path: Path) -> None:
    rows = [
        _row(host="mars", capture=PENDING),
        _row(id="r2", persona_host="nope", capture=PENDING),
        _row(id="r3", agent="nobody", capture=PENDING),
        _row(id="r4", capture={"state": "captured", "adapters": ["nope"]}),
    ]
    problems = _problems(_tree(tmp_path, _doc(surfaces=BASE["surfaces"] + rows)))
    for needle in ("host 'mars'", "persona_host 'nope'", "agent 'nobody'", "captured adapters ['nope']"):
        assert _any(problems, needle), needle


def test_an_unreadable_source_registry_leaves_every_agent_unknown(tmp_path: Path) -> None:
    root = _tree(tmp_path, files={"config/agents/source_registry.yaml": "entries: 3\n"})
    assert any("ci_rca" in p for p in _problems(root))


def test_persona_id_agent_refused(tmp_path: Path) -> None:
    files = {
        "docs/contracts/executor-personas.yaml": "personas:\n  - {persona: plan_critic, registry_key: plan-critique}\n",
        "ontheloop/agents/source_registry.yaml": ("entries:\n  - {canonical_id: ci_rca}\n  - {canonical_id: plan-critique}\n"),
    }
    bad = _tree(
        tmp_path / "bad", _doc(surfaces=BASE["surfaces"] + [_row(id="r2", agent="plan_critic", capture=PENDING)]), files
    )
    problems = [p for p in _problems(bad) if "agent " in p]
    assert len(problems) == 1 and "L1" in problems[0] and "'plan_critic'" in problems[0] and "'plan-critique'" in problems[0]
    good = _tree(
        tmp_path / "good", _doc(surfaces=BASE["surfaces"] + [_row(id="r2", agent="plan-critique", capture=PENDING)]), files
    )
    assert [p for p in _problems(good) if "agent " in p] == []
    odd = _tree(tmp_path / "odd", _doc(surfaces=BASE["surfaces"] + [_row(id="r3", agent=["x"], capture=PENDING)]), files)
    assert _any(_problems(odd), "L1", "agent")


def test_a_persona_of_the_projects_own_part_is_known_by_its_registry_key(tmp_path: Path) -> None:
    surfaces = BASE["surfaces"] + [_row(id="r2", agent="terraform_plan_reviewer", capture=PENDING)]
    files = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in persona_index.rels()}
    assert _any(
        _problems(_tree(tmp_path, _doc(surfaces=surfaces), files)), "'terraform_plan_reviewer'", "'terraform-plan-review'"
    )


def test_ci_workflows_copy_disagreement_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    _write(root, "config/telemetry/capture.yaml", "ci_workflows: []\n")
    assert _any(_problems(root), "L5")


def test_persona_host_missing_from_image_consumers_fails(tmp_path: Path) -> None:
    doc = _doc(surfaces=BASE["surfaces"] + [_row(persona_host="local_container", capture=PENDING)])
    root = _tree(tmp_path, doc)
    _write(root, "config/persona_image.yaml", "consumers:\n  fargate: {status: pending}\n")
    assert _any(_problems(root), "L5", "local_container")


def test_review_by_lapsed_fails_only_in_the_full_tier_check(tmp_path: Path) -> None:
    lapsed = {**PENDING, "review_by": "2026-12-01"}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [_row(capture=lapsed)]))
    assert _problems(root) == []
    problems = subject.review_by_problems(root, TODAY)
    assert len(problems) == 1 and "2026-12-01" in problems[0]
    assert subject.review_by_problems(root, dt.date(2026, 11, 30)) == []


def test_exempt_call_sites_reads_only_exempt_rows(tmp_path: Path) -> None:
    rows = [_row(call_sites=["./x/"], capture=EXEMPT), _row(id="r2", call_sites=["y"], capture=PENDING)]
    root = _tree(tmp_path, _doc(surfaces=rows))
    assert subject.exempt_call_sites(root) == {"x"}


def test_registered_coverage_check_appends_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _tree(tmp_path, files={"scripts/rogue.py": WITHHELD_SRC})
    monkeypatch.setattr(subject._common, "ROOT", root)
    failed: list[str] = []
    subject.validate_capture_coverage(failed)
    assert "scripts/rogue.py" in failed[0]


def test_registered_review_by_check_appends_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lapsed = {**PENDING, "review_by": "2026-12-01"}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [_row(capture=lapsed)]))
    monkeypatch.setattr(subject._common, "ROOT", root)
    failed: list[str] = []
    subject.validate_capture_review_by(failed)
    assert "2026-12-01" in failed[0]


def test_missing_ports_and_decisions_files_fail_the_rows_that_need_them(tmp_path: Path) -> None:
    doc = _doc(
        surfaces=BASE["surfaces"]
        + [
            _row(persona_host="local_container", capture=EXEMPT),
            _row(id="r2", capture={"state": "captured", "adapters": ["x"]}),
        ]
    )
    root = _tree(tmp_path, doc)
    _write(root, "docs/contracts/ports.yaml", "ports: []\n")
    (root / "docs/DECISIONS.md").unlink()
    problems = _problems(root)
    assert _any(problems, "persona_host 'local_container'")
    assert _any(problems, "captured adapters ['x']")
    assert _any(problems, "no '## Decision N:' header")


def test_yaml_date_review_by_is_read_as_a_date(tmp_path: Path) -> None:
    pending = {**PENDING, "review_by": dt.date(2026, 12, 1)}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [_row(capture=pending)]))
    assert _problems(root) == []
    assert "2026-12-01" in subject.review_by_problems(root, TODAY)[0]


def test_unparseable_python_is_not_a_surface(tmp_path: Path) -> None:
    bad = 'import scripts.llm.client "withheld" (\n'
    assert _problems(_tree(tmp_path, files={"scripts/broken.py": bad})) == []


def test_malformed_duplicate_and_unknown_state_rows_fail(tmp_path: Path) -> None:
    rows = [
        "not a mapping",
        {"host": "local"},
        _row(id="dup", capture=PENDING),
        _row(id="dup", capture=PENDING),
        _row(id="odd", capture={"state": "maybe"}),
    ]
    problems = _problems(_tree(tmp_path, _doc(surfaces=BASE["surfaces"] + rows)))
    assert _any(problems, "malformed")
    assert _any(problems, "duplicate row id dup")
    assert _any(problems, "'maybe' is not captured, exempt or pending")


def test_one_anchor_on_two_rows_fails(tmp_path: Path) -> None:
    shared = _row(
        id="b",
        host="github_actions",
        workflows=BASE["surfaces"][0]["workflows"],
        modules=["scripts/mod.py"],
        capture=PENDING,
    )
    dup = {**shared, "id": "c"}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [shared, dup]), files={"scripts/mod.py": IMPORT_SRC})
    problems = _problems(root)
    assert _any(problems, "L2", "expected exactly one")
    assert _any(problems, "L3", "scripts/mod.py", "expected exactly one")


def test_review_by_check_needs_a_registry(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / AGENTS).unlink()
    assert _any(subject.review_by_problems(root, TODAY), AGENTS)


def test_registered_checks_pass_a_clean_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subject._common, "ROOT", _tree(tmp_path))
    failed: list[str] = []
    subject.validate_capture_coverage(failed)
    subject.validate_capture_review_by(failed)
    assert failed == []


def test_manifest_entries_register_both_tiers() -> None:
    tree = ast.parse((REPO / "scripts/checks/misc/_manifest.py").read_text(encoding="utf-8"))
    entries: dict[str, dict[str, Any]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Entry":
            kw = {k.arg: ast.literal_eval(k.value) for k in node.keywords if isinstance(k.value, ast.Constant)}
            entries[kw["name"]] = kw
    cov, review = entries["validate_capture_coverage"], entries["validate_capture_review_by"]
    assert cov.get("pre") is True and cov["full_segment"] == "full_after_lint" and "pre_globs" not in cov
    assert "pre" not in review and review["full_segment"] == "full_after_lint"


def test_repository_registry_passes() -> None:
    assert subject.coverage_problems(REPO) == []


def _decided_sections() -> list[tuple[int, dict[str, Any], str]]:
    from scripts import decisions_md

    text = (REPO / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    out = []
    for match, block in decisions_md.iter_decision_sections(text):
        env = decisions_md.extract_entry_envelope(block)
        if env and env.get("status") == "Decided":
            out.append((int(match.group(1)), env, match.group(0)))
    return out


def _gate_number() -> int:
    numbers = [n for n, env, head in _decided_sections() if 235 in (env.get("amends") or []) and "config/agents.yaml" in head]
    assert numbers
    return max(numbers)


def test_the_agent_surface_list_is_instance_content() -> None:
    assert (role_table()["agents"].root, AGENTS) == ("instance", "ontheloop/agents/agents.yaml")
    assert (REPO / AGENTS).is_file()
    assert not (REPO / "config/agents.yaml").exists()


def test_capture_decision_delegates_the_registry() -> None:
    delegating = [
        n
        for n, env, _ in _decided_sections()
        if any(
            d.get("key") == f"{AGENTS}#surfaces" and d.get("change_rule") == "contract_amendment"
            for d in env.get("delegates") or []
        )
    ]
    assert delegating
    number = max(delegating)
    env = next(e for n, e, _ in _decided_sections() if n == number)
    assert env["kind"]["value"] == "direction"
    header = (REPO / AGENTS).read_text(encoding="utf-8")
    assert f"Decision {number}" in header
    assert f"Decision {_gate_number()}" in header


def test_review_by_remedy_names_the_human_gate(tmp_path: Path) -> None:
    lapsed = {**PENDING, "review_by": "2026-12-01"}
    root = _tree(tmp_path, _doc(surfaces=BASE["surfaces"] + [_row(capture=lapsed)]))
    gate = _gate_number()
    [problem] = subject.review_by_problems(root, TODAY)
    assert "Decision 235's human gate" in problem and f"(Decision {gate})" in problem
    header = (REPO / AGENTS).read_text(encoding="utf-8")
    flat = " ".join(line.lstrip("# ").strip() for line in header.splitlines() if line.startswith("#"))
    assert f"Decision 235's human gate (Decision {gate}), with a dated reason comment on the row" in flat
    assert "renew by a reviewed edit" not in flat
