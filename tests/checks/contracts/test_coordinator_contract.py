"""Content test for docs/contracts/coordinator.yaml: pointers resolve and no ids leak."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from tests.fixtures.contract_comments import comment_above

_ROOT = Path(__file__).parents[3]
_CONTRACT_PATH = _ROOT / "docs" / "contracts" / "coordinator.yaml"
_TEXT = _CONTRACT_PATH.read_text(encoding="utf-8")
_DOC = yaml.safe_load(_TEXT)
_ID_SHAPES = [
    r"cmsg_[A-Za-z0-9]{6,}",
    r"session_[A-Za-z0-9]{10,}",
    r"trig_[A-Za-z0-9]{6,}",
    r"chan_[A-Za-z0-9]{6,}",
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    r"\b\d{12}\b",
]


def _see_values(node: Any) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "see" and isinstance(value, str):
                found.append(value)
            else:
                found.extend(_see_values(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_see_values(item))
    return found


def _dotted(doc: Any, path: str) -> bool:
    for part in path.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return False
        doc = doc[part]
    return True


def test_see_pointers_resolve() -> None:
    pointers = _see_values(_DOC)
    assert pointers
    for pointer in pointers:
        file_part, _, anchor = pointer.partition("#")
        target = _ROOT / file_part
        assert target.is_file(), pointer
        if not anchor:
            continue
        if file_part.endswith(".yaml"):
            assert _dotted(yaml.safe_load(target.read_text(encoding="utf-8")), anchor), pointer
        else:
            assert anchor in target.read_text(encoding="utf-8"), pointer


def test_pointer_line_names_the_shared_copy() -> None:
    assert "coordinator/coordinator.yaml" in _DOC["surfaces"]["pointer_line"]


def test_no_ids_in_text() -> None:
    for shape in _ID_SHAPES:
        assert not re.search(shape, _TEXT), shape


def test_consumer_row_names_the_contract() -> None:
    arch = yaml.safe_load((_ROOT / "docs" / "contracts" / "instruction-architecture.yaml").read_text(encoding="utf-8"))
    consumers = next(v for v in arch.values() if isinstance(v, dict) and "repo_less_coordinator" in v)
    assert "coordinator.yaml" in consumers["repo_less_coordinator"]["notes"]


def test_structure_bars_nested_doing_agents_but_allows_gates() -> None:
    structure = _flat(_DOC["roles"]["structure"])
    assert "starts no planning or implementation agent of its own (Decision 229 cl.2)" in structure
    assert "may run the repo's verdict gates and advisor consults as subagents" in structure


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_build_merge_reads_the_github_approval() -> None:
    items = [_flat(item) for item in _DOC["standing_authorisation"]]
    bound = [item for item in items if "binds, on code review PROCEED + green CI" in item]
    assert len(bound) == 1
    for needle in (
        "no second operator word",
        "validate_merge_step, which reads the operator's GitHub approval of that sidecar (Decision 246 cl.3-4)",
        (
            "the operator's word on the final diff stays required for CODEOWNERS paths (rec-2827), hook and other "
            "security code, IAM, spend and deploys not run by the reviewed CI channel"
        ),
        "overrides always_ask handling",
        "a loosened test or assertion",
    ):
        assert needle in bound[0], needle
    assert "has no commit after that plan merge" not in bound[0]
    build = next(step for step in _DOC["lifecycle"]["steps"] if step["step"] == "build")
    assert _flat(build["rule"]).endswith("that standing_authorisation does not already cover.")
    write_the_plan = next(step for step in _DOC["lifecycle"]["steps"] if step["step"] == "write_the_plan")
    assert "never by a chat word alone" in _flat(write_the_plan["rule"])
    paste = [_flat(item) for item in _DOC["approvals"] if "Text to approve is pasted inline" in item]
    assert len(paste) == 1 and "approval run's link" in paste[0]
    acting = [_flat(item) for item in _DOC["approvals"] if "is given in that worker" in item]
    assert len(acting) == 1
    assert "except approved text a build places under standing_authorisation" in acting[0]
    assert acting[0].endswith("whose approval is the operator's GitHub approval of its sidecar.")
    assert "its run on GitHub" in _flat(_DOC["approvals"][0])
    record = [_flat(item) for item in _DOC["approvals"] if item.startswith("Record every approval")]
    assert len(record) == 1 and "approval run link" in record[0]
    handoff = _flat(_DOC["templates"]["handoff_note"])
    assert "Approved text: <sidecar path and approval run link;" in handoff
    assert _DOC["contract"]["contract_version"] == 5
    gated = [_flat(item) for item in _DOC["always_ask"]["items"] if "approval-routing.yaml" in _flat(item)]
    assert len(gated) == 1 and "other wording is notice class and needs no word" in gated[0]
    assert not any("governing contract text" in _flat(item) for item in _DOC["always_ask"]["items"])
    entry = next(e for e in _DOC["amendment_log"] if "PLAN-coordinator-approval-run" in _flat(e["summary"]))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(entry["date"]))
    assert entry["semantic_break"] is True


def test_cross_workspace_key_lists_tags_and_marks_makeshift() -> None:
    cw = _DOC["cross_workspace"]
    assert "rec-5713" in cw["makeshift"] and "Decision 197" in cw["makeshift"]
    assert "ws-" in cw["tag"]
    for token in re.findall(r"\bws-[A-Za-z0-9-]+", cw["tag"]):
        assert re.fullmatch(r"[a-z][a-z0-9-]*", token), token
    for key in (
        "tags_only",
        "edit",
        "claim",
        "offer",
        "take",
        "decline",
        "read",
        "overlap",
        "non_rec_notices",
        "limits",
    ):
        assert isinstance(cw[key], str) and cw[key].strip(), key
    assert "rec-5713" in cw["limits"] and "records no actor" in _flat(cw["limits"])
    assert "workspace" in _DOC["terms"]
    routing = yaml.safe_load((_ROOT / "docs" / "contracts" / "approval-routing.yaml").read_text(encoding="utf-8"))
    assert "cross_workspace" not in routing["gated"]["yaml_keys"]["docs/contracts/coordinator.yaml"]
    tags_only = _flat(cw["tags_only"])
    assert "never write ownership into context or file" in tags_only and "rec_history" in tags_only
    assert "cross_workspace" in _DOC["coordinator_operations"]["other_coordinators"]
    recs = yaml.safe_load((_ROOT / "docs" / "contracts" / "ops_recommendations.yaml").read_text(encoding="utf-8"))
    semantics = str(recs["fields"]["tags"]["semantics"])
    assert "recs_by_tag" in semantics and "no NAMED_READS verb" not in semantics


def test_pauses_live_on_named_recs() -> None:
    text = _flat(_DOC["coordinator_operations"]["pauses"])
    for phrase in ("--pause-rec", "--raise-pause", "priority_blockers", "rec-5713", "never a category", "names rec ids"):
        assert phrase in text, phrase
    assert "Before each dispatch wave" in text


def test_pause_tags_name_their_module() -> None:
    text = (_ROOT / "docs" / "contracts" / "ops_recommendations.yaml").read_text(encoding="utf-8")
    fields = yaml.safe_load(text)["fields"]
    tags = _flat(fields["tags"]["semantics"])
    for phrase in ("paused", "pause-review-YYYY-MM-DD", "pause-raised", "scripts/ops_portal/rec_pause.py"):
        assert phrase in tags, phrase
    assert "not checked by the writer" in tags
    assert "rec-5713 owns the writer check" in comment_above(text, "fields", "tags", "semantics")
    assert "PAUSED line" in _flat(fields["context"]["governance_notes"])


def test_orient_names_its_one_warehouse_read() -> None:
    command = (_ROOT / ".claude" / "commands" / "orient.md").read_text(encoding="utf-8")
    assert "-m scripts.roadmap.priority_blockers --paused" in command
    assert "### Pause and blocker rendering (deliverable Section 5)" in command
    skill = (_ROOT / ".claude" / "skills" / "orient" / "SKILL.md").read_text(encoding="utf-8")
    constraint = next(line for line in skill.splitlines() if line.startswith("**Read-from-preflight-cache constraint"))
    assert "the one exception is the Inputs pause and blocker read" in constraint
