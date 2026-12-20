"""Guards: every instruction surface names merge_pr as the merge step (rec-6368)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SURFACES = [
    "AGENTS.md",
    "docs/contracts/git-ops.yaml",
    ".claude/skills/implement/SKILL.md",
    ".claude/commands/plan.md",
    ".claude/commands/audit.md",
    "docs/contracts/coordinator.yaml",
]
MCP_FREE = ["AGENTS.md", ".claude/skills/implement/SKILL.md", ".claude/commands/plan.md", ".claude/commands/audit.md"]
MCP_MERGE_TOKENS = ("merge_pull_request", "enable_pr_auto_merge")


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _yaml(rel: str) -> dict:
    return yaml.safe_load(_text(rel))


def _find(node: object, key: str) -> object:
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            found = _find(v, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for v in node:
            found = _find(v, key)
            if found is not None:
                return found
    return None


def test_surfaces_name_merge_pr() -> None:
    missing = [s for s in SURFACES if "scripts.session.merge_pr" not in _text(s)]
    assert not missing, missing
    gitops = _yaml("docs/contracts/git-ops.yaml")
    assert "scripts.session.merge_pr" in str(_find(gitops, "push_pr_ci_merge_flow"))
    assert "merge_pr" in str(_find(gitops, "resolves_trailer"))


def test_no_surface_instructs_the_mcp_merge() -> None:
    offenders = [s for s in MCP_FREE if any(t in _text(s) for t in MCP_MERGE_TOKENS)]
    assert not offenders, offenders
    gitops = _yaml("docs/contracts/git-ops.yaml")
    for key in ("push_pr_ci_merge_flow", "resolves_trailer"):
        value = str(_find(gitops, key))
        assert not any(t in value for t in MCP_MERGE_TOKENS), key


def test_standing_instructions_template_carries_merge_rule() -> None:
    template = str(_find(_yaml("docs/contracts/coordinator.yaml")["templates"], "standing_instructions"))
    assert "scripts.session.merge_pr" in template
    assert "release valve" in template
