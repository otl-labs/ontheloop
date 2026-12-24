"""The plan file's way from a routed manual run's planning job to its approved job, run against a stand-in aws."""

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
LANES = {
    "sandbox": (".github/workflows/terraform-apply-sandbox.yml", "apply-sandbox", "gated-apply"),
    "reconcile": (".github/workflows/reconcile.yml", "apply-reconcile", "gated-apply-reconcile"),
}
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


def _step(lane: str, side: int, step_id: str) -> dict[str, Any]:
    path, *jobs = LANES[lane]
    steps = _load(str(ROOT / path))["jobs"][jobs[side]]["steps"]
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
        (self.root / workspace / "tf").mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "FAKE_S3": str(self.s3),
            "GITHUB_OUTPUT": str(output),
            "CONVERGENCE_BUCKET": "bucket",
            "WORKDIR": "tf",
            **{name: fill(str(value)) for name, value in (step.get("env") or {}).items()},
        }
        done = subprocess.run(
            ["bash", "-e", "-c", fill(step["run"])],
            cwd=self.root / workspace,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode, output.read_text(encoding="utf-8"), done.stdout + done.stderr


@pytest.mark.parametrize("lane", sorted(LANES))
def test_the_approved_job_gets_the_stored_bytes(tmp_path: Path, lane: str) -> None:
    runner = Runner(tmp_path)
    (tmp_path / "plan/tf").mkdir(parents=True)
    (tmp_path / "plan/tf/plan.bin").write_bytes(b"the plan")
    run = {"github.run_id": "11", "github.run_attempt": "2"}
    code, output, log = runner.run(_step(lane, 0, "store_fresh_plan"), "plan", run)
    assert (code, output, log) == (0, f"key=tfplan/dispatch/{lane}/11-2.bin\n", "")

    producer = LANES[lane][1]
    emitted = {f"needs.{producer}.outputs.fresh_plan_key": output.strip().removeprefix("key=")}
    code, _, log = runner.run(_step(lane, 1, "fetch_fresh_plan"), "approved", emitted)
    assert (code, log) == (0, "")
    assert hashlib.sha256((tmp_path / "approved/tf/plan.bin").read_bytes()).digest() == hashlib.sha256(b"the plan").digest()


@pytest.mark.parametrize("lane", sorted(LANES))
def test_a_stored_plan_is_never_replaced(tmp_path: Path, lane: str) -> None:
    runner = Runner(tmp_path)
    (tmp_path / "plan/tf").mkdir(parents=True)
    run = {"github.run_id": "11", "github.run_attempt": "1"}
    for content, expected in ((b"first", 0), (b"second", 254)):
        (tmp_path / "plan/tf/plan.bin").write_bytes(content)
        code, output, _ = runner.run(_step(lane, 0, "store_fresh_plan"), "plan", run)
        assert (code, bool(output)) == (expected, expected == 0)
    assert (tmp_path / f"s3/bucket/tfplan/dispatch/{lane}/11-1.bin").read_bytes() == b"first"


@pytest.mark.parametrize("lane", sorted(LANES))
@pytest.mark.parametrize("key", ["tfplan/dispatch/gone.bin", ""])
def test_a_missing_plan_fails_the_approved_job(tmp_path: Path, lane: str, key: str) -> None:
    values = {f"needs.{LANES[lane][1]}.outputs.fresh_plan_key": key}
    code, _, _ = Runner(tmp_path).run(_step(lane, 1, "fetch_fresh_plan"), "approved", values)
    assert code != 0
    assert not (tmp_path / "approved/tf/plan.bin").exists()


@pytest.mark.parametrize("lane", sorted(LANES))
def test_the_clean_up_rule_covers_the_stored_plan(lane: str) -> None:
    text = (ROOT / "terraform/personal/ducklake_lambdas.tf").read_text(encoding="utf-8")
    found = re.search(r'\bdispatch_plan_data_prefix\s*=\s*"([^"]+)"', text)
    assert found is not None
    assert _step(lane, 0, "store_fresh_plan")["env"]["KEY"].startswith(f"{found.group(1)}/{lane}/")
