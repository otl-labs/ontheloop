"""The agent machine account's grant is one Write collaborator (PLAN-agent-own-github-login, rec-6293)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from tests.fixtures.terraform_hcl_blocks import find_resource_block, tf_dir_file_texts

_REPO_ROOT = Path(__file__).resolve().parents[3]
_TF_GITHUB_DIR = _REPO_ROOT / "terraform" / "github"
_INVENTORY = _REPO_ROOT / "docs" / "contracts" / "account-credential-inventory.yaml"
_TYPE = "github_repository_collaborator"
_FILE = "terraform/github/collaborators.tf"


def test_agent_collaborator_is_one_write_grant() -> None:
    texts = tf_dir_file_texts(_TF_GITHUB_DIR)
    blocks = [m for text in texts.values() for m in re.findall(rf'resource\s+"{_TYPE}"\s+"(\w+)"', text)]
    assert blocks == ["agent"]
    block = find_resource_block(texts["collaborators.tf"], _TYPE, "agent")
    assert re.search(r'permission\s*=\s*"push"', block)
    assert re.search(r"repository\s*=\s*github_repository\.this\.name", block)
    assert re.search(r'username\s*=\s*"otl-labs-agent"', block)


def test_the_agent_account_has_an_inventory_row() -> None:
    rows = yaml.safe_load(_INVENTORY.read_text(encoding="utf-8"))["rows"]
    matching = [r for r in rows if _FILE in str(r.get("location", ""))]
    assert len(matching) == 1
    [row] = matching
    assert (row["provider"], row["owner_today"], row["status"]) == ("GitHub", "company", "company")
    assert "otl-labs-agent" not in " ".join(str(v) for v in row.values())
