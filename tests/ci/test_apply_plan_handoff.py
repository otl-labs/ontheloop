"""The plan file's way from an apply run's preview job to its approved job, run against a stand-in aws."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts.verify_ci_workflow import _load

ROOT = Path(__file__).parents[2]
WORKFLOW = ".github/workflows/terraform-apply-sandbox.yml"
# put-object honours --if-none-match '*' and get-object fails on a missing key, as S3 does.
FAKE_AWS = r"""#!/usr/bin/env bash
set -eu
[ "$1" = s3api ] || exit 64
verb=$2; shift 2; bucket= key= body= create_only= out=
while [ $# -gt 0 ]; do
  case $1 in
    --bucket) bucket=$2; shift 2 ;;
    --key) key=$2; shift 2 ;;
    --body) body=$2; shift 2 ;;
    --if-none-match) [ "$2" = "*" ] || exit 64; create_only=1; shift 2 ;;
    --*) exit 64 ;;
    *) out=$1; shift ;;
  esac
done
[ -n "$bucket" ] && [ -n "$key" ] || exit 64
object="$FAKE_S3/$bucket/$key"
case $verb in
  put-object) [ -z "$create_only" ] || [ ! -e "$object" ] || { echo PreconditionFailed >&2; exit 254; }
              mkdir -p "$(dirname "$object")"; cp "$body" "$object"; echo '{"ETag": "x"}' ;;
  get-object) [ -e "$object" ] || { echo NoSuchKey >&2; exit 254; }; cp "$object" "$out"; echo '{"ETag": "x"}' ;;
  *) exit 64 ;;
esac
"""


def _step(job: str, step_id: str) -> dict[str, Any]:
    steps = _load(str(ROOT / WORKFLOW))["jobs"][job]["steps"]
    return next(step for step in steps if step.get("id") == step_id)


class Runner:
    """Runs one step body the way the runner does: bash -e with the step's own env, expressions filled in."""

    def __init__(self, tmp_path: Path) -> None:
        self.root, self.s3 = tmp_path, tmp_path / "s3"
        (tmp_path / "bin").mkdir()
        fake = tmp_path / "bin/aws"
        fake.write_text(FAKE_AWS, encoding="utf-8")
        fake.chmod(0o755)

    def run(self, step: dict[str, Any], workspace: str, values: dict[str, str]) -> tuple[int, str, str]:
        def fill(text: str) -> str:
            return re.sub(r"\$\{\{\s*(.+?)\s*\}\}", lambda found: values[found.group(1)], text)

        output = self.root / "output"
        output.write_text("", encoding="utf-8")
        cwd = self.root / workspace / (step.get("working-directory") or ".")
        (self.root / workspace / "terraform/personal").mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_S3": str(self.s3),
            "GITHUB_OUTPUT": str(output),
            "CONVERGENCE_BUCKET": "bucket",
            "WORKDIR": "terraform/personal",
            **{name: fill(str(value)) for name, value in (step.get("env") or {}).items()},
        }
        done = subprocess.run(
            ["bash", "-e", "-c", fill(step["run"])],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, output.read_text(encoding="utf-8"), done.stdout + done.stderr


KEY = "needs.preview.outputs.plan_key"


def test_the_approved_job_gets_the_stored_bytes(tmp_path: Path) -> None:
    runner = Runner(tmp_path)
    (tmp_path / "plan/terraform/personal").mkdir(parents=True)
    (tmp_path / "plan/terraform/personal/plan.bin").write_bytes(b"the plan")
    run = {"github.run_id": "11", "github.run_attempt": "2"}
    code, output, log = runner.run(_step("preview", "persist"), "plan", run)
    assert (code, output, log) == (0, "key=tfplan/personal/apply/11-2.bin\n", "")

    code, _, log = runner.run(_step("gated-apply", "fetch_plan"), "approved", {KEY: output.strip().removeprefix("key=")})
    assert (code, log) == (0, "")
    fetched = (tmp_path / "approved/terraform/personal/plan.bin").read_bytes()
    assert hashlib.sha256(fetched).digest() == hashlib.sha256(b"the plan").digest()


def test_a_stored_plan_is_never_replaced(tmp_path: Path) -> None:
    runner = Runner(tmp_path)
    (tmp_path / "plan/terraform/personal").mkdir(parents=True)
    run = {"github.run_id": "11", "github.run_attempt": "1"}
    for content, expected in ((b"first", 0), (b"second", 254)):
        (tmp_path / "plan/terraform/personal/plan.bin").write_bytes(content)
        code, output, _ = runner.run(_step("preview", "persist"), "plan", run)
        assert (code, bool(output)) == (expected, expected == 0)
    assert (tmp_path / "s3/bucket/tfplan/personal/apply/11-1.bin").read_bytes() == b"first"


@pytest.mark.parametrize("key", ["tfplan/personal/apply/gone.bin", ""])
def test_a_missing_plan_fails_the_approved_job(tmp_path: Path, key: str) -> None:
    code, _, _ = Runner(tmp_path).run(_step("gated-apply", "fetch_plan"), "approved", {KEY: key})
    assert code != 0
    assert not (tmp_path / "approved/terraform/personal/plan.bin").exists()


def test_the_plan_is_stored_where_the_plan_role_may_write_and_only_there() -> None:
    key = _step("preview", "persist")["env"]["KEY"]
    assert key == "tfplan/personal/apply/${{ github.run_id }}-${{ github.run_attempt }}.bin"
    role = (ROOT / "terraform/personal/oidc_trusted_plan_role.tf").read_text(encoding="utf-8")
    assert re.findall(r'actions\s*=\s*\["s3:PutObject"\]\s*resources\s*=\s*\["\$\{[^}]+\}/([^"]+)"\]', role) == [
        "tfplan/personal/*"
    ]
