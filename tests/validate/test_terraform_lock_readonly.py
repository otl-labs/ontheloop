"""Tests for the _terraform.py readonly-lockfile hardening (rec-3318/3369/3919/4110).

A NEW module rather than an addition to tests/validate/test_terraform_checks.py -- that file is
at 474 SLOC and stays untouched (Decision 128 decompose-never-raise; out of scope, Decision 59).

TestCommittedInitsAreReadonly holds the committed CI and hand-run init commands to the same rule (rec-7540).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from scripts.checks import _common
from scripts.checks._terraform import (
    _readonly_flag_for,
    run_terraform_checks,
    run_terraform_creds_free,
    tracked_lock_files,
)


def _chdir_root(cmd: list[str]) -> str:
    return next(a.split("=", 1)[1] for a in cmd if a.startswith("-chdir="))


def _ok(_cmd: list[str], **_kwargs: object) -> MagicMock:
    result = MagicMock()
    result.returncode = 0
    result.stdout = ""
    result.stderr = ""
    return result


class TestTerraformGateLockReadonly:
    def test_terraform_gate_leaves_lock_unmodified(self) -> None:
        """init for terraform/personal and terraform/github carries -lockfile=readonly;
        the test patches tracked_lock_files to the personal and github locks, so terraform/bootstrap
        (untracked here) gets no -lockfile=readonly."""
        calls: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            calls.append(cmd)
            return _ok(cmd)

        with (
            patch("scripts.checks._terraform.shutil.which", return_value="/usr/bin/terraform"),
            patch(
                "scripts.checks._terraform.tracked_lock_files",
                return_value=["terraform/personal/.terraform.lock.hcl", "terraform/github/.terraform.lock.hcl"],
            ),
            patch("scripts.checks._common.run", side_effect=mock_run),
        ):
            failed: list[str] = []
            run_terraform_creds_free(failed)

        init_calls = {_chdir_root(c): c for c in calls if "init" in c}
        assert "-lockfile=readonly" in init_calls["terraform/personal"]
        assert "-lockfile=readonly" in init_calls["terraform/github"]
        assert "-lockfile=readonly" not in init_calls["terraform/bootstrap"]
        assert failed == []

    def test_drift_check_init_is_readonly(self) -> None:
        """run_terraform_checks' informational backend init also carries the flag."""
        calls: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            calls.append(cmd)
            return _ok(cmd)

        with (
            patch("scripts.checks._terraform.validate_terraform_try"),
            patch("scripts.checks._terraform.shutil.which", return_value="/usr/bin/terraform"),
            patch(
                "scripts.checks._terraform.tracked_lock_files",
                return_value=["terraform/personal/.terraform.lock.hcl"],
            ),
            patch("scripts.checks._common.run", side_effect=mock_run),
        ):
            failed: list[str] = []
            run_terraform_checks(failed)

        reconfigure_calls = [c for c in calls if "-reconfigure" in c]
        assert len(reconfigure_calls) == 1
        assert "-lockfile=readonly" in reconfigure_calls[0]

    def test_readonly_drift_failure_is_named_not_skipped(self, capsys) -> None:
        """A readonly-refused drift is a named, un-retried failure -- never proxy_blocked, never
        silently swallowed as a skip."""
        calls: list[list[str]] = []

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            calls.append(cmd)
            result = MagicMock()
            if "init" in cmd:
                result.returncode = 1
                result.stdout = ""
                result.stderr = (
                    "Error: Provider dependency changes detected\n\n"
                    "Changes to the required provider dependencies were detected, but the lock\n"
                    'file is read-only. To use and record these requirements, run "terraform init"\n'
                    'without the "-lockfile=readonly" flag.\n'
                )
            else:
                result.returncode = 0
                result.stdout = ""
                result.stderr = ""
            return result

        with (
            patch("scripts.checks._terraform.shutil.which", return_value="/usr/bin/terraform"),
            patch(
                "scripts.checks._terraform.tracked_lock_files",
                return_value=["terraform/personal/.terraform.lock.hcl"],
            ),
            patch("scripts.checks._common.run", side_effect=mock_run),
        ):
            failed: list[str] = []
            run_terraform_creds_free(failed, roots=("terraform/personal",))

        captured = capsys.readouterr()
        init_calls = [c for c in calls if "init" in c]
        assert len(init_calls) == 1
        assert failed == ["Terraform init [terraform/personal]"]
        assert "FAIL:" in captured.out
        assert "validate_terraform_lock_coherence" in captured.out
        assert "SKIP:" not in captured.out

    def test_drift_check_reports_lock_drift_distinctly(self, capsys) -> None:
        """The informational init's drift failure prints the lock-drift line, not the
        credentials-missing one."""

        def mock_run(cmd: list[str], **kwargs: object) -> MagicMock:
            result = MagicMock()
            if "-reconfigure" in cmd:
                result.returncode = 1
                result.stdout = ""
                result.stderr = "Error: Provider dependency changes detected\n"
            else:
                result.returncode = 0
                result.stdout = ""
                result.stderr = ""
            return result

        with (
            patch("scripts.checks._terraform.validate_terraform_try"),
            patch("scripts.checks._terraform.shutil.which", return_value="/usr/bin/terraform"),
            patch(
                "scripts.checks._terraform.tracked_lock_files",
                return_value=["terraform/personal/.terraform.lock.hcl"],
            ),
            patch("scripts.checks._common.run", side_effect=mock_run),
        ):
            failed: list[str] = []
            run_terraform_checks(failed)

        captured = capsys.readouterr()
        assert "lock drift (readonly init refused)" in captured.out
        assert "credentials missing" not in captured.out

    def test_git_unavailable_falls_back_to_readonly_for_existing_locks(self, tmp_path: Path) -> None:
        """tracked_lock_files() returning None (git unavailable) falls back to readonly for any
        root whose lock file exists on disk -- fail closed, never trusting an unmeasurable
        tracking state. Hermetic: a tmp root, never the real tree."""
        root_dir = tmp_path / "terraform" / "personal"
        root_dir.mkdir(parents=True)
        (root_dir / ".terraform.lock.hcl").write_text("", encoding="utf-8")

        with patch("scripts.checks._common.ROOT", tmp_path):
            assert _readonly_flag_for("terraform/personal", None) == ["-lockfile=readonly"]
            assert _readonly_flag_for("terraform/absent", None) == []


class TestTrackedLockDiscovery:
    def test_tracked_lock_is_listed(self, tmp_path: Path) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        lock_dir = tmp_path / "terraform" / "widget"
        lock_dir.mkdir(parents=True)
        (lock_dir / ".terraform.lock.hcl").write_text("", encoding="utf-8")
        subprocess.run(["git", "add", "terraform/widget/.terraform.lock.hcl"], cwd=tmp_path, check=True)

        assert tracked_lock_files(tmp_path) == ["terraform/widget/.terraform.lock.hcl"]

    def test_gitignored_lock_is_excluded(self, tmp_path: Path) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        (tmp_path / ".gitignore").write_text("terraform/**/.terraform.lock.hcl\n", encoding="utf-8")
        subprocess.run(["git", "add", ".gitignore"], cwd=tmp_path, check=True)
        lock_dir = tmp_path / "terraform" / "bootstrap"
        lock_dir.mkdir(parents=True)
        (lock_dir / ".terraform.lock.hcl").write_text("", encoding="utf-8")
        subprocess.run(
            ["git", "add", "terraform/bootstrap/.terraform.lock.hcl"], cwd=tmp_path, check=False
        )  # gitignored -- git silently refuses, never staged

        assert tracked_lock_files(tmp_path) == []

    def test_non_repo_directory_returns_none(self, tmp_path: Path) -> None:
        assert tracked_lock_files(tmp_path) is None

    def test_git_absent_returns_none(self) -> None:
        with patch("scripts.checks._terraform.subprocess.run", side_effect=FileNotFoundError):
            assert tracked_lock_files(Path("/nonexistent")) is None

    def test_real_repo_tracks_exactly_bootstrap_personal_and_github(self) -> None:
        """UNPATCHED -- catches a discovery defect the patched gate cases above cannot, and stops
        TestRepoLocksCoherent (validate_terraform_lock_coherence's own test) from passing
        vacuously as examined(0) if the tracking state ever changes."""
        assert tracked_lock_files(_common.ROOT) == [
            "terraform/bootstrap/.terraform.lock.hcl",
            "terraform/github/.terraform.lock.hcl",
            "terraform/organization/.terraform.lock.hcl",
            "terraform/personal/.terraform.lock.hcl",
        ]


_INIT = re.compile(r"\bterraform(?:\s+-chdir=\S+)?\s+init\b")
_QUOTED_OR_COMMENT = re.compile(r"""("(?:\\.|[^"\\])*"|'[^']*')|(?<![^\s;&|()])#.*""")
_SEPARATOR = re.compile(r"\|\||&&|[;|]|(?<![<>])&(?!>)")
_TEXT = re.compile(r"""(?:echo|printf)\s|\w+=(?:"[^"]*|'[^']*)""" + _INIT.pattern)
_SUBSTITUTED = re.compile(r"(?:\$\(|`)[^)`]*" + _INIT.pattern)
_ACTION = ".github/actions/terraform-init-retry/action.yml"


def _init_commands(script: str) -> list[str]:
    """Each `terraform [-chdir=X] init` command of a shell script; comments and echoed or assigned text are not commands."""
    lines = [_QUOTED_OR_COMMENT.sub(lambda m: m.group(1) or "", line) for line in script.replace("\\\n", " ").splitlines()]
    segments = [segment.strip() for line in lines for segment in _SEPARATOR.split(line)]
    return [s for s in segments if _INIT.search(s) and (not _TEXT.match(s) or _SUBSTITUTED.search(s))]


def _run_bodies(node: object) -> list[str]:
    if isinstance(node, list):
        return [body for item in node for body in _run_bodies(item)]
    if isinstance(node, dict):
        own = [node["run"]] if isinstance(node.get("run"), str) else []
        return own + [body for value in node.values() for body in _run_bodies(value)]
    return []


def _ci_init_commands() -> dict[str, list[str]]:
    root = _common.ROOT
    documents = [*root.glob(".github/workflows/*.yml"), *root.glob(".github/actions/*/action.yml")]
    scripts = {path: [path.read_text(encoding="utf-8")] for path in root.glob("scripts/ci/*.sh")}
    bodies = {path: _run_bodies(yaml.safe_load(path.read_text(encoding="utf-8"))) for path in documents} | scripts
    found = {
        str(path.relative_to(root)): [c for body in texts for c in _init_commands(body)] for path, texts in bodies.items()
    }
    return {name: commands for name, commands in found.items() if commands}


class TestCommittedInitsAreReadonly:
    def test_every_ci_init_is_readonly(self) -> None:
        commands = _ci_init_commands()
        assert {_ACTION, ".github/workflows/terraform-provider-mirror-seed.yml", "scripts/ci/provider_mirror_seed.sh"} <= set(
            commands
        )
        assert [f"{name}: {c}" for name, found in commands.items() for c in found if "-lockfile=readonly" not in c] == []

    @pytest.mark.parametrize(
        ("script", "expected"),
        [
            ("terraform init -input=false", 1),
            ('out=$(terraform init "$X" 2>&1)', 1),
            ('bash quiet.sh log -- terraform -chdir="$DIR" init -a || exit 1', 1),
            ("terraform -chdir=a \\\n  init -b", 1),
            ("terraform init -a && terraform init -b", 2),
            ("# terraform init", 0),
            ('echo "terraform init transient error"', 0),
            ("terraform plan -input=false", 0),
            ('echo "$(terraform init)"', 1),
            ('echo "$(date): terraform init failed"', 0),
            ("echo start & terraform init", 1),
            ('msg="terraform init failed"', 0),
            ('printf "%s" "terraform init failed"', 0),
            ('echo "a # b"; terraform init', 1),
            ('TF_LOG="debug" terraform init', 1),
            ("A='b c' terraform init", 1),
        ],
    )
    def test_init_command_forms(self, script: str, expected: int) -> None:
        assert len(_init_commands(script)) == expected

    def test_a_flag_in_a_trailing_comment_does_not_count(self) -> None:
        assert _init_commands("terraform init -input=false # -lockfile=readonly") == ["terraform init -input=false"]

    def test_shared_action_passes_the_flag_to_terraform(self, tmp_path: Path) -> None:
        """Runs the action's own init script against a stub terraform and reads the arguments it received."""
        stub = tmp_path / "terraform"
        stub.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "$ARGS_LOG"\n', encoding="utf-8")
        stub.chmod(0o755)
        log = tmp_path / "args"
        action = yaml.safe_load((_common.ROOT / _ACTION).read_text(encoding="utf-8"))
        env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "ARGS_LOG": str(log), "BACKEND_CONFIG": "b.hcl"}
        subprocess.run(["bash", "-e", "-c", action["runs"]["steps"][0]["run"]], env=env, cwd=tmp_path, check=True)
        assert log.read_text(encoding="utf-8").splitlines() == [
            "init",
            "-input=false",
            "-lockfile=readonly",
            "-backend-config=b.hcl",
        ]

    @pytest.mark.parametrize(
        ("section", "key"),
        [("provider_init_and_mirror", "backend_region"), ("tfvars_and_remote_state_recovery", "state_location")],
    )
    def test_hand_run_init_instructions_are_readonly(self, section: str, key: str) -> None:
        contract = yaml.safe_load(
            (_common.ROOT / "docs/contracts/terraform-cc-web-operations.yaml").read_text(encoding="utf-8")
        )
        assert "-lockfile=readonly" in contract[section][key]
