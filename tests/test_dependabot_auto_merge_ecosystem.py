"""Ecosystem gate of scripts/ci/dependabot_auto_merge.sh (rec-6570); test_dependabot_auto_merge_wiring.py has the rest."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ci" / "dependabot_auto_merge.sh"
MINOR_UPDATE = "version-update:semver-minor"


def _run(tmp_path: Path, ecosystem: str, update_type: str) -> tuple[bool, str]:
    """(whether the script called gh, its step summary) for a provider bump's title."""
    called, summary, gh = tmp_path / "called", tmp_path / "summary.md", tmp_path / "gh"
    gh.write_text(f"#!/bin/sh\ntouch '{called}'\n", encoding="utf-8")
    gh.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_STEP_SUMMARY": str(summary),
        "PR_URL": "https://github.com/example-org/example-repo/pull/1",
        "PR_TITLE": "Bump integrations/github from 6.12.1 to 6.13.0 in /terraform/github",
        "PACKAGE_ECOSYSTEM": ecosystem,
        "UPDATE_TYPE": update_type,
    }
    subprocess.run(["bash", str(SCRIPT)], env=env, check=True, capture_output=True, timeout=60)
    return called.exists(), summary.read_text(encoding="utf-8")


@pytest.mark.parametrize("update_type", [MINOR_UPDATE, ""])
@pytest.mark.parametrize("ecosystem", ["terraform", "Terraform", "new_one", ""])
def test_an_ecosystem_off_the_list_is_never_armed(tmp_path: Path, ecosystem: str, update_type: str) -> None:
    armed, summary = _run(tmp_path, ecosystem, update_type)
    assert not armed
    assert f"'{ecosystem or '<empty>'}' is never auto-merged" in summary


@pytest.mark.parametrize("ecosystem", ["pip", "github_actions", "docker"])
def test_a_listed_ecosystem_is_still_armed(tmp_path: Path, ecosystem: str) -> None:
    assert _run(tmp_path, ecosystem, MINOR_UPDATE)[0]
