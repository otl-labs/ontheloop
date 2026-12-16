"""rec-4539 guard: the GitHub Models PAT secret, its grants and its env var are gone from the prod Lambda root.

The secret agent-platform-github-pat was deleted rather than moved to SSM because the GitHub Models API was retired.
Pure text/YAML predicates (red cases on synthetic input) plus handler behaviour; no network, terraform or AWS.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from tests.fixtures.terraform_hcl_blocks import tf_dir_file_texts

_ROOT = Path(__file__).resolve().parents[1]
_TF_DIR = _ROOT / "terraform" / "personal"
_FORBIDDEN = (
    'resource "aws_secretsmanager_secret" "github_pat"',
    "aws_secretsmanager_secret.github_pat",
    "GITHUB_PAT_SECRET_ARN",
    "agent-platform-github-pat",
)


def _strip_comments(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _forbidden_hits(file_texts: dict[str, str]) -> list[str]:
    return [
        f"{name}: {needle}" for name, text in file_texts.items() for needle in _FORBIDDEN if needle in _strip_comments(text)
    ]


def _domains_name_pat(contract: dict) -> list[str]:
    return [d for d in contract["patterns"]["domains"] if "GitHub PAT" in d]


def _secrets_manager_names(contract: dict) -> list[str]:
    return [e.get("name", "") for e in contract["iam_requirements"]["secrets_manager"] if isinstance(e, dict)]


class TestPatSurfaceRetired:
    def test_real_tree_has_no_pat_secret_grant_or_env_var(self) -> None:
        assert _forbidden_hits(tf_dir_file_texts(_TF_DIR)) == []

    def test_red_case_secret_resource(self) -> None:
        hits = _forbidden_hits({"x.tf": 'resource "aws_secretsmanager_secret" "github_pat" {\n}\n'})
        assert hits

    def test_red_case_env_var(self) -> None:
        assert _forbidden_hits({"x.tf": "      GITHUB_PAT_SECRET_ARN = foo\n"})

    def test_comments_are_ignored(self) -> None:
        assert _forbidden_hits({"x.tf": "# GITHUB_PAT_SECRET_ARN was removed\n"}) == []

    def test_contracts_drop_the_pat(self) -> None:
        smh = yaml.safe_load((_ROOT / "docs/contracts/secret-material-handling.yaml").read_text(encoding="utf-8"))
        ip = yaml.safe_load((_ROOT / "docs/contracts/inference-provider.yaml").read_text(encoding="utf-8"))
        assert _domains_name_pat(smh) == []
        assert "agent-platform-github-pat" not in _secrets_manager_names(ip)

    def test_red_case_contracts_still_naming_pat(self) -> None:
        assert _domains_name_pat({"patterns": {"domains": ["GitHub PAT -- x"]}})
        assert "agent-platform-github-pat" in _secrets_manager_names(
            {"iam_requirements": {"secrets_manager": [{"name": "agent-platform-github-pat"}]}}
        )
