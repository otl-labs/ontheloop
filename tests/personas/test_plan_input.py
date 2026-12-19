"""The plan_critic provider: contract-valid input, head content as data, rule documents and scope files from base_root."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from scripts.personas import execute, materialise, plan_input
from scripts.personas.materialise import Unusable

ROOT = Path(__file__).resolve().parents[2]
SCOPE_FILE = "VALUE = 1\n"
SHA = "a" * 40
PERSONA = "plan_critic"
PLAN_REL = "docs/plans/PLAN-sample.yaml"
SIDECAR_REL = "docs/plans/approved/sample.yaml"
RESOLUTION = {"change_id": "o/r#7", "head_sha": SHA}
PLAN = {
    "slug": "sample",
    "schema_version": 6,
    "intent": "x",
    "scope": [
        {"file": "scripts/sample_module.py", "action": "Create"},
        {"file": "scripts/personas/gone_module.py", "action": "Modify"},
    ],
}
DRAFT = (
    "## Decision {{N}}: Drafted\n\n```yaml\nnumber: {{N}}\nsignificance:\n  value: numbered_decision\n  justification: r.\n"
    "kind:\n  value: direction\n  justification: j.\n```\n\n**Status:** Decided\n\n"
    "**Options considered:** a second table -- rejected: it would drift.\n"
)
RULE_DOCS = (
    plan_input.PROJECT_CONTEXT,
    plan_input.NORTH_STAR,
    plan_input.DECISIONS,
    plan_input.DEPLOY_PATHS,
    plan_input.DECISION_ENTRY,
    plan_input.DECISION_KIND,
)


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _snap(tmp_path: Path, plan: Any = PLAN, extra: dict[str, str] | None = None) -> Path:
    snap = tmp_path / "snap"
    text = plan if isinstance(plan, str) else yaml.safe_dump(plan)
    _write(snap, {PLAN_REL: text, "scripts/sample_module.py": SCOPE_FILE, **(extra or {})})
    return snap


def _build(snap: Path, base: Path = ROOT, plan_paths: list[str] | None = None) -> dict[str, Any]:
    paths = [PLAN_REL] if plan_paths is None else plan_paths
    return materialise.build_input(snap, PERSONA, RESOLUTION, paths, base_root=base)


def _base(tmp_path: Path, files: dict[str, str | bytes] | None = None) -> Path:
    base = tmp_path / "base"
    for rel in (*RULE_DOCS, plan_input.ROADMAP, "docs/ROADMAP-PLATFORM-ARCHIVE.yaml"):
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, base / rel)
    for rel, content in (files or {}).items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            (base / rel).write_bytes(content)
        else:
            (base / rel).write_text(content, encoding="utf-8")
    return base


def _sidecar() -> str:
    blocks = [{"id": "b", "file": "docs/DECISIONS.md", "before": "", "after": DRAFT}]
    return yaml.safe_dump({"schema_version": 1, "slug": "sample", "blocks": blocks})


def test_plan_critic_input_has_every_contract_field(tmp_path: Path) -> None:
    body = _build(_snap(tmp_path, extra={SIDECAR_REL: _sidecar()}), _base(tmp_path, {"scripts/sample_module.py": SCOPE_FILE}))
    contract = yaml.safe_load((ROOT / execute.CONTRACTS / f"{PERSONA}.yaml").read_text(encoding="utf-8"))
    jsonschema.validate(body, contract["input_schema"])
    assert set(body) == set(contract["input_schema"]["required"])
    assert body["change_id"] == "o/r#7" and body["head_sha"] == SHA
    assert materialise.PROVIDERS[PERSONA] is plan_input.build
    assert body["approved_text"] == _sidecar()
    assert body["approved_text_record"].count("\n") == 2 and "fingerprint=" in body["approved_text_record"]
    assert "VALUE = 1" in body["scope_files"]


def test_head_content_is_never_imported(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    evil = f"from pathlib import Path\nPath({str(marker)!r}).write_text('x')\n"
    snap = _snap(tmp_path, extra={"scripts/evil_critic_probe.py": evil, "conftest.py": evil, "sitecustomize.py": evil})
    _build(snap)
    assert not marker.exists() and "evil_critic_probe" not in sys.modules
    tagged = "slug: sample\nschema_version: 6\nintent: !!python/object/apply:os.system ['true']\n"
    with pytest.raises(Unusable) as exc:
        _build(_snap(tmp_path / "t", tagged))
    assert exc.value.failure == "input_unusable"


def test_absent_sidecar_gives_empty_strings(tmp_path: Path) -> None:
    body = _build(_snap(tmp_path))
    assert body["approved_text"] == "" and body["approved_text_record"] == ""


def test_rule_documents_read_base_root(tmp_path: Path) -> None:
    base = tmp_path / "base"
    for rel in (*RULE_DOCS, plan_input.ROADMAP, "docs/ROADMAP-PLATFORM-ARCHIVE.yaml"):
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, base / rel)
    head = dict.fromkeys(RULE_DOCS, "HEAD VERSION\n")
    body = _build(_snap(tmp_path, extra=head), base)
    assert body["project_context"] == (base / plan_input.PROJECT_CONTEXT).read_text(encoding="utf-8")
    assert body["north_star"] == (base / plan_input.NORTH_STAR).read_text(encoding="utf-8")
    assert body["decisions"] == (base / plan_input.DECISIONS).read_text(encoding="utf-8")
    assert "HEAD VERSION" not in body["governance_contracts"]
    (base / plan_input.NORTH_STAR).unlink()
    with pytest.raises(Unusable) as exc:
        _build(_snap(tmp_path / "again"), base)
    assert exc.value.failure == "input_unusable" and plan_input.NORTH_STAR in exc.value.detail


def test_plan_obligations_reads_the_head_sidecar(tmp_path: Path) -> None:
    without = _build(_snap(tmp_path / "a"))["plan_obligations"]
    with_sidecar = _build(_snap(tmp_path / "b", extra={SIDECAR_REL: _sidecar()}))["plan_obligations"]
    assert "decision_drafts: none" in without
    assert "decision_drafts: 1 drafted" in with_sidecar


def test_scope_files_mark_absent_paths(tmp_path: Path) -> None:
    base = _base(tmp_path / "a", {"scripts/sample_module.py": SCOPE_FILE})
    text = _build(_snap(tmp_path / "a"), base)["scope_files"]
    assert "=== scripts/sample_module.py ===\nVALUE = 1" in text
    assert "=== scripts/personas/gone_module.py ===\n(absent at main)" in text
    binary = _base(tmp_path / "bin", {"scripts/sample_module.py": b"\xff\xfe"})
    assert "(not UTF-8 at main)" in _build(_snap(tmp_path / "bin"), binary)["scope_files"]


def test_scope_files_are_read_at_main_not_head(tmp_path: Path) -> None:
    snap = _snap(tmp_path, extra={"scripts/sample_module.py": "VALUE = 'stale head copy'\n"})
    base = _base(tmp_path, {"scripts/sample_module.py": "VALUE = 'main copy'\n"})
    text = _build(snap, base)["scope_files"]
    assert "main copy" in text and "stale head copy" not in text


def test_scope_files_show_no_more_of_main_than_tree_main(tmp_path: Path) -> None:
    payload = "SECRET-CONTENT"
    paths = [".git/config", "pkg/__pycache__/mod.py", "pkg/mod.pyc"]
    plan = {**PLAN, "scope": [{"file": rel, "action": "Modify"} for rel in paths]}
    base = _base(tmp_path, dict.fromkeys(paths, payload))
    text = _build(_snap(tmp_path, plan), base)["scope_files"]
    assert payload not in text and text.count("(not in tree main)") == len(paths)


def test_missing_plan_is_input_incomplete(tmp_path: Path) -> None:
    with pytest.raises(Unusable) as exc:
        _build(_snap(tmp_path), plan_paths=[])
    assert exc.value.failure == "input_incomplete"
    with pytest.raises(Unusable) as exc2:
        _build(_snap(tmp_path / "empty", ""))
    assert exc2.value.failure == "input_incomplete"


def test_named_tier_items_are_projected_even_without_a_scope_match(tmp_path: Path) -> None:
    plan = {**PLAN, "phase": "T4.29 c1 and c3", "context": ["names T4.32 too"]}
    body = _build(_snap(tmp_path, plan))
    items = {row["id"]: row for row in yaml.safe_load(body["roadmap_items"])["items"]}
    assert {"T4.29", "T4.32"} <= set(items)
    assert items["T4.29"]["matched"] == []


def test_scope_files_carry_the_index_preamble(tmp_path: Path) -> None:
    base = _base(tmp_path / "a", {"scripts/sample_module.py": SCOPE_FILE})
    text = _build(_snap(tmp_path / "a"), base)["scope_files"]
    head, _, rest = text.partition("# end of index\n")
    assert head.startswith("# Index of this blob") and "input_schema" not in head
    assert rest.startswith("=== scripts/sample_module.py ===\nVALUE = 1\n\n=== scripts/personas/gone_module.py ===\n")
    lines = text.split("\n")
    row = next(x for x in head.splitlines() if x.startswith("scripts/sample_module.py | blob lines "))
    start = int(row.split("blob lines ")[1].split("-")[0])
    assert lines[start - 1] == "=== scripts/sample_module.py ==="
