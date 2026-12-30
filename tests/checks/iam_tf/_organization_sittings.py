"""Runs terraform/organization/sittings scripts against a stub aws that records every call (rec-7724)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
SITTINGS = _REPO_ROOT / "terraform" / "organization" / "sittings"
MANAGEMENT = "1" * 12
OTHER = "2" * 12
ENTRY_SCRIPTS = {"seed.sh": "root", "preplan.sh": "role", "apply.sh": "role", "alarm_proof.sh": "role"}
ARGS = {"apply.sh": ["digest", "tree", "1"]}
READ_VERBS = ("get-", "list-", "describe-", "head-", "wait")

_STUB = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$STUB_LOG"
case "$*" in
  *"get-caller-identity --query Arn"*) echo "$STUB_ARN" ;;
  *"get-caller-identity --query Account"*) echo "$STUB_ACCOUNT" ;;
  *"describe-organization --query Organization.MasterAccountId"*) [ -n "$STUB_MASTER" ] && echo "$STUB_MASTER" || exit 254 ;;
  *"get-role --role-name PlatformAdmin"*)
    [ "$STUB_PROBE" = present ] && { echo '{}'; exit 0; }
    echo "An error occurred ($STUB_PROBE) when calling the GetRole operation" >&2; exit 254 ;;
  *"get-parameter"*) exit 254 ;;
esac
"""


@dataclass
class World:
    """One AWS account as the stub answers for it, and what the operator types."""

    account: str = MANAGEMENT
    typed: str = MANAGEMENT
    master: str = MANAGEMENT
    probe: str = "NoSuchEntity"
    arn: str = ""


@dataclass
class Result:
    code: int
    out: str
    calls: list[str] = field(default_factory=list)

    @property
    def writes(self) -> list[str]:
        """Calls whose verb is no read; an unknown verb counts as a write."""
        return [c for c in self.calls if not c.split()[1].startswith(READ_VERBS)]


def run_sitting(script: str, world: World, tmp: Path) -> Result:
    tmp.mkdir(parents=True, exist_ok=True)
    stub_dir = tmp / "bin"
    stub_dir.mkdir()
    for name, body in {"aws": _STUB, "curl": "#!/usr/bin/env bash\nexit 22\n"}.items():
        (stub_dir / name).write_text(body, encoding="utf-8")
        (stub_dir / name).chmod(0o755)
    log = tmp / "calls"
    log.touch()
    default_arn = {
        "root": f"arn:aws:iam::{world.account}:root",
        "role": f"arn:aws:sts::{world.account}:assumed-role/OrganizationAdmin/operator",
    }[ENTRY_SCRIPTS[script]]
    env = {
        "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(tmp),
        "HOME": str(tmp),
        "STUB_LOG": str(log),
        "STUB_ARN": world.arn or default_arn,
        "STUB_ACCOUNT": world.account,
        "STUB_MASTER": world.master,
        "STUB_PROBE": world.probe,
        "SEED_SETTLE_SECONDS": "0",
    }
    done = subprocess.run(
        ["bash", str(SITTINGS / script), *ARGS.get(script, [])],
        input=world.typed + "\n",
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    return Result(done.returncode, done.stdout + done.stderr, log.read_text(encoding="utf-8").splitlines())
