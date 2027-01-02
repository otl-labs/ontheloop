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
SIT = "3" * 12
ENTRY_SCRIPTS = {
    "seed.sh": "root",
    "preplan.sh": "role",
    "apply.sh": "role",
    "alarm_proof.sh": "role",
    "org_log_check.sh": "role",
    "sit_invite.sh": "role",
    "detach_policy.sh": "role",
    "tfvars_write.sh": "role",
}
# Scripts for the other two accounts, with the role each runs as.
MEMBER_SCRIPTS = {
    "sit_way_in.sh": "OrganizationAccountAccessRole",
    "sit_check.sh": "AccountAdmin",
    "sit_log_probe.sh": "AccountAdmin",
    "sit_accept.sh": "AccountAdmin",
    "sit_close_old_way.sh": "AccountAdmin",
}
FIRST_SCRIPTS = {"sit_release.sh": "OrganizationAdmin"}
ARGS = {
    "apply.sh": ["digest", "tree", "1"],
    "org_log_check.sh": ["2027-01-06T15:00:00Z"],
    "sit_invite.sh": ["send"],
    "detach_policy.sh": ["baseline", "sit"],
    "tfvars_write.sh": ["alerts_email"],
    "sit_release.sh": ["out"],
}
READ_VERBS = ("get-", "list-", "describe-", "head-", "filter-log-events", "wait")

_STUB = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$STUB_LOG"
n=0
while IFS=$'\x1f' read -r want answer code; do
  n=$((n + 1))
  [[ "$*" == $want ]] && [ ! -e "$STUB_LOG.once.$n" ] || continue
  [ "$code" != once ] || { : > "$STUB_LOG.once.$n"; code=0; }
  [ "${code:-0}" = 0 ] && echo -e "$answer" || echo -e "$answer" >&2
  exit "${code:-0}"
done <<< "$STUB_REPLIES"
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
    typed_after: tuple[str, ...] = ()
    args: tuple[str, ...] | None = None
    # (glob over the whole command, answer, exit code or "once" for a single use); the first match answers.
    replies: tuple[tuple[str, str, str], ...] = ()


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
    }.get(
        ENTRY_SCRIPTS.get(script, ""),
        f"arn:aws:sts::{world.account}:assumed-role/{(MEMBER_SCRIPTS | FIRST_SCRIPTS).get(script)}/operator",
    )
    env = {
        "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}",
        "TMPDIR": str(tmp),
        "HOME": str(tmp),
        "STUB_LOG": str(log),
        "STUB_ARN": world.arn or default_arn,
        "STUB_ACCOUNT": world.account,
        "STUB_MASTER": world.master,
        "STUB_PROBE": world.probe,
        "STUB_REPLIES": "\n".join("\x1f".join(row) for row in world.replies),
        "SEED_SETTLE_SECONDS": "0",
        "SETTLE_SECONDS": "0",
    }
    done = subprocess.run(
        ["bash", str(SITTINGS / script), *(world.args if world.args is not None else ARGS.get(script, []))],
        input="\n".join((world.typed, *world.typed_after)) + "\n",
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=60,
    )
    return Result(done.returncode, done.stdout + done.stderr, log.read_text(encoding="utf-8").splitlines())
