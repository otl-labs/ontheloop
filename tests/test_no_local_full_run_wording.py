"""No push surface names a local full run as its precondition, and the Decision that ended it is recorded."""

import re
from pathlib import Path

import yaml

_GIT_OPS = Path("docs/contracts/git-ops.yaml")
_RED_MAIN = Path("docs/contracts/red-main-recovery.yaml")
_COMMAND = Path(".claude/commands/implement.md")
_DECISION_FILES = (Path("docs/DECISIONS.md"), Path("docs/DECISIONS_ARCHIVE.md"))
_AMENDED = {163, 203, 217, 226, 244, 245, 254, 281}


def _strings(node: object) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [s for value in node.values() for s in _strings(value)]
    if isinstance(node, list):
        return [s for value in node for s in _strings(value)]
    return []


def _flat(node: object) -> str:
    return " ".join(" ".join(_strings(node)).split())


def test_push_flow_names_no_full_tier() -> None:
    contract = yaml.safe_load(_GIT_OPS.read_text(encoding="utf-8"))
    surfaces = {
        "handoff_sequence.description": contract["handoff_sequence"]["description"],
        "push_pr_ci_merge_flow": contract["push_pr_ci_merge_flow"],
        "rebase_phase_distinction.commit_flow_time": contract["rebase_phase_distinction"]["commit_flow_time"],
        "mechanical_conflict_classes": contract["mechanical_conflict_classes"],
    }
    for name, node in surfaces.items():
        text = _flat(node)
        assert "full tier" not in text, name
        assert "--verify-head" not in text, name


def test_command_review_lane_names_no_full_tier() -> None:
    assert "run the full tier again and" not in _COMMAND.read_text(encoding="utf-8")


def test_red_main_recovery_names_no_full_tier_before_handoff() -> None:
    contract = yaml.safe_load(_RED_MAIN.read_text(encoding="utf-8"))

    def _find(node: object, key: str) -> list[object]:
        if not isinstance(node, dict):
            return []
        found = [node[key]] if key in node else []
        return found + [hit for value in node.values() for hit in _find(value, key)]

    (slo_clock,) = _find(contract, "slo_clock")
    repair = _flat(contract["procedure"]["fast_lane_repair"])
    assert "full tier" not in _flat(slo_clock)
    assert "full tier" not in repair
    assert "handoff_sequence" in repair


def _entries() -> dict[int, str]:
    entries: dict[int, str] = {}
    for path in _DECISION_FILES:
        parts = re.split(r"(?m)^## Decision (\d+):", path.read_text(encoding="utf-8"))
        entries.update({int(number): body for number, body in zip(parts[1::2], parts[2::2])})
    return entries


def test_decision_is_recorded() -> None:
    entries = _entries()
    recorded = [
        number
        for number, body in entries.items()
        if "(Decided)" in body.splitlines()[0]
        and (amends := re.search(r"(?m)^amends: \[([\d, ]+)\]$", body))
        and {int(n) for n in amends[1].split(",")} == _AMENDED
    ]
    assert recorded, "no Decided entry amends the eight"
    (number,) = recorded
    for amended in sorted(_AMENDED):
        assert f"> **Amended by Decision {number} (" in entries[amended], amended


def test_two_tier_full_row_names_main_only() -> None:
    rows = [line for line in Path("AGENTS.md").read_text(encoding="utf-8").splitlines() if line.startswith("| Full |")]
    assert len(rows) == 1
    when = rows[0].split("|")[2].strip()
    assert "post-merge on `main`" in when
    for word in ("handoff", "hand-off", "local"):
        assert word not in when.lower(), word
    assert when == yaml.safe_load(_GIT_OPS.read_text(encoding="utf-8"))["two_tier_presubmit_model"]["full"]["when"]
