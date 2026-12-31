"""Run one command in a throwaway copy of a commit, with no network and no privileges (rec-7848).

Callers get the command's own exit code and output, or a named reason why nothing ran. The box needs root to build: a cloud
session is root, a GitHub runner has sudo without a password, and anywhere else it refuses.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from scripts.checks._source_roots import source_roots_from_pyproject_text
from scripts.checks._testpaths import PYPROJECT_REL

RAN = "ran"
TIMED_OUT = "timed_out"
UNAVAILABLE = "box_unavailable"

OUTPUT_CAP = 64 * 1024
MAX_TIMEOUT_S = 3600
_SETUP_ALLOWANCE_S = 30
_HELPER_TIMEOUT_S = 60
_TIMEOUT_SENT = "timeout: sending signal "
_SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Runs as root in new namespaces, then drops to uid 65534. The ready line is printed only after the drop, so a protection
# that fails leaves no ready line and the command never starts. Order matters: bind the sources, move the box to /tmp,
# check out, attach the virtual environment (so no file of the commit is written into it), make every other mount
# read-only, then cover the hidden folders.
_BUILD = r"""
set -euo pipefail
stage=$1 repo=$2 commit=$3 ready=$4 venv=$5 path=$6 package_path=$7 limit=$8 command=$9 python=${10}
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null HOME=/nonexistent
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'
stores=0
bind_store() {  # a checkout may borrow objects from another one, which may borrow in turn
  local source=$1 store=$stage/objects/$stores line
  stores=$((stores + 1))
  mkdir "$store"
  mount -n --bind "$source" "$store"
  echo "/tmp/objects/${store##*/}" >> "$stage/stores"
  if [ ! -f "$source/info/alternates" ]; then return 0; fi
  while IFS= read -r line; do
    case "$line" in ''|'#'*) ;; /*) bind_store "$line" ;; *) bind_store "$source/$line" ;; esac
  done < "$source/info/alternates"
  mount -n --bind /dev/null "$store/info/alternates"
}
# brings the box's own loopback up, so a command can reach a stub it started; `ip` is missing on some images
"$python" -I -S -c 'import fcntl, socket, struct; fcntl.ioctl(socket.socket(), 0x8914, struct.pack("16sh14x", b"lo", 1))'
common=$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)
mount -n --make-rprivate /
mount -n -t tmpfs -o size=1g,mode=755,nosuid,nodev box "$stage"
mkdir "$stage/objects" "$stage/home" "$stage/tmp" "$stage/copy"
bind_store "$common/objects"
if [ -n "$venv" ]; then mkdir "$stage/venv"; mount -n --bind "$venv" "$stage/venv"; fi
if [ -f "$common/shallow" ]; then cp "$common/shallow" "$stage/shallow"; fi
mount -n --move "$stage" /tmp
cd /tmp/copy
git init -q --template= -b main .
if [ -f /tmp/shallow ]; then mv /tmp/shallow .git/shallow; fi
mkdir -p .git/info
echo .venv > .git/info/exclude
mv /tmp/stores .git/objects/info/alternates
git config remote.origin.url /tmp/copy
git config remote.origin.fetch '+refs/heads/*:refs/remotes/origin/*'
git update-ref refs/heads/main "$commit"
git update-ref refs/remotes/origin/main "$commit"
git checkout -q --detach "$commit"
# mkdir fails, and nothing runs, when the commit itself holds a .venv
if [ -n "$venv" ]; then mkdir .venv; mount -n --move /tmp/venv .venv; rmdir /tmp/venv; fi
find . -path ./.venv -prune -o -exec chown -h 65534:65534 {} +
chown 65534:65534 /tmp/home /tmp/tmp
findmnt -rno TARGET | while IFS= read -r target; do
  target=$(printf '%b' "$target")
  case "$target" in /tmp|/proc|/proc/*) continue ;; esac
  mount -n -o remount,bind,ro "$target" 2>/dev/null && continue
  if [ "$target" = / ]; then echo "the root mount stays writable" >&2; exit 1; fi
  mount -n -t tmpfs -o ro,size=4k covered "$target"
done
for hidden in /home /root /run /mnt /media /srv /var/tmp /dev/shm; do
  if [ -d "$hidden" ]; then mount -n -t tmpfs -o ro,size=4k,mode=755 hidden "$hidden"; fi
done
ulimit -u 512
ulimit -c 0
code=0
timeout -v -k 5 "$limit" env -i PATH="$path" HOME=/tmp/home TMPDIR=/tmp/tmp LANG=C.UTF-8 \
  PYTHONPATH="$package_path" \
  setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs --bounding-set=-all --inh-caps=-all --ambient-caps=-all \
  bash -c 'printf "%s\n" "$0"; exec bash -c "$1" 2>&1' "$ready" "$command" </dev/null || code=$?
exit "$code"
"""


@dataclass(frozen=True)
class BoxResult:
    """outcome says whether the command ran; exit_code is set only when it finished."""

    outcome: str
    commit: str
    exit_code: int | None = None
    output: str = ""
    truncated: bool = False
    reason: str = ""


def _root_prefix() -> list[str] | None:
    if os.geteuid() == 0:
        return []
    probe = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False, timeout=_HELPER_TIMEOUT_S)  # noqa: S607
    return ["sudo", "-n"] if probe.returncode == 0 else None


def _git(repo: Path, *args: str) -> str:
    argv = ["git", "-C", str(repo), *args]
    return subprocess.run(argv, capture_output=True, encoding="utf-8", check=True, timeout=_HELPER_TIMEOUT_S).stdout


def _package_path(repo: Path, commit: str) -> str:
    """The copy's own package folders, first on the import path: the shared .venv installs another checkout's."""
    if not _git(repo, "ls-tree", "--full-tree", "--name-only", commit, PYPROJECT_REL).strip():
        return ""
    roots = source_roots_from_pyproject_text(_git(repo, "show", f"{commit}:{PYPROJECT_REL}")).roots
    return os.pathsep.join(f"/tmp/copy/{root.base}" for root in roots if root.base != ".")


def _python() -> tuple[str, str]:
    """The caller's virtual environment, if it runs in one, and the folder its python has inside the box."""
    if sys.prefix != sys.base_prefix:
        return sys.prefix, "/tmp/copy/.venv/bin"
    return "", str(Path(sys.executable).parent)


def run(command: str, *, repo: Path, commit: str, timeout_s: int = 60) -> BoxResult:
    """Run command with bash in a disposable checkout of commit in repo; origin/main there is commit too.

    The result's outcome is RAN (exit_code is the command's own), TIMED_OUT (stopped after timeout_s seconds) or UNAVAILABLE
    (nothing ran; reason says why). Its commit is the full id once resolved, else the text that was passed.
    """
    if not (isinstance(command, str) and isinstance(commit, str) and isinstance(repo, Path)):
        return BoxResult(UNAVAILABLE, str(commit), reason="command and commit must be text and repo a Path")
    if type(timeout_s) is not int or not 1 <= timeout_s <= MAX_TIMEOUT_S:
        return BoxResult(UNAVAILABLE, commit, reason=f"timeout_s must be a whole number from 1 to {MAX_TIMEOUT_S}")
    resolved = commit
    try:
        resolved = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}").strip()
        prefix = _root_prefix()
        if prefix is None:
            return BoxResult(UNAVAILABLE, resolved, reason="the box needs root, or sudo without a password")
        ready = secrets.token_hex(16)
        venv, python_dir = _python()
        path = f"{python_dir}:/usr/local/bin:/usr/bin:/bin"
        with tempfile.TemporaryDirectory(prefix="command_box_") as stage:
            source = [stage, str(repo.resolve()), resolved, ready]
            inputs = [venv, path, _package_path(repo, resolved), str(timeout_s), command, sys.executable]
            argv = [*prefix, "env", "-i", f"PATH={_SYSTEM_PATH}", "LANG=C.UTF-8"]
            argv += ["timeout", "-k", "5", str(timeout_s + _SETUP_ALLOWANCE_S)]
            argv += ["unshare", "-pmniu", "--fork", "--kill-child", "--mount-proc", "--"]
            return _collect([*argv, "bash", "-c", _BUILD, "box", *source, *inputs], resolved, ready)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return BoxResult(UNAVAILABLE, resolved, reason=str(exc))


def _collect(argv: list[str], commit: str, ready: str) -> BoxResult:
    """Read the ready line, then the command's output up to the cap; without the ready line nothing ran."""
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, bufsize=0, start_new_session=True
        ) as process,
    ):
        assert process.stdout is not None
        first = process.stdout.readline().decode("ascii", "replace").strip()
        kept, truncated = bytearray(), False
        while chunk := os.read(process.stdout.fileno(), 65536):
            truncated = truncated or len(kept) + len(chunk) > OUTPUT_CAP
            kept += chunk[: OUTPUT_CAP - len(kept)]
        exit_code = process.wait()
        errors.seek(0)
        setup_errors = errors.read().decode("utf-8", "replace").strip()
    if first != ready:
        return BoxResult(UNAVAILABLE, commit, reason=setup_errors[-4096:] or "setup failed")
    output = kept.decode("utf-8", "replace")
    # the command's own stderr goes to its output, so only the root-owned timeout can write this line
    if _TIMEOUT_SENT in setup_errors:
        return BoxResult(TIMED_OUT, commit, output=output, truncated=truncated)
    return BoxResult(RAN, commit, exit_code=exit_code, output=output, truncated=truncated)
