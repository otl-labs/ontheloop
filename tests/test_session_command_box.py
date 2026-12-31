"""The box's guarantees, each read from inside a real box (rec-7848)."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts.checks.executor.validate_executor_boundary import _load_boundary_patterns
from scripts.session import command_box
from scripts.session.command_box import RAN, TIMED_OUT, UNAVAILABLE, BoxResult

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="env: the box is built from Linux namespaces")

REPO_ROOT = Path(__file__).resolve().parent.parent

_REPORT = r"""
import json, os, resource, socket, subprocess
import ontheloop

def writable(folder):
    try:
        path = os.path.join(folder, "box_probe")
        open(path, "w").close()
        os.unlink(path)
        return True
    except OSError:
        return False

def reaches(address):
    try:
        with socket.create_connection(address, timeout=2):
            return True
    except OSError:
        return False

HIDDEN = ("/home", "/root", "/run", "/mnt", "/media", "/srv", "/var/tmp", "/dev/shm")
stub = socket.create_server(("127.0.0.1", 0))
mounts = [line.split()[1].encode().decode("unicode_escape") for line in open("/proc/self/mounts")]
folders = {folder for folder in mounts if os.path.isdir(folder)} | {"/", "/etc", "/usr", "/var", "/opt", "/tmp"}
status = dict(line.rstrip("\n").split(":\t", 1) for line in open("/proc/self/status") if ":\t" in line)
git = lambda *args: subprocess.run(["git", *args], capture_output=True, encoding="utf-8").stdout.strip()
print(json.dumps({
    # a host's mount under /proc stays listed beneath the box's new proc, where its path is a plain folder of that proc
    "not_read_only": sorted(
        f for f in folders
        if not os.statvfs(f).f_flag & os.ST_RDONLY and (f == "/proc" or os.stat(f).st_dev != os.stat("/proc").st_dev)
    ),
    "writable": sorted(folder for folder in folders if writable(folder)),
    "copy_writable": writable(os.getcwd()),
    "mount_namespace": os.readlink("/proc/self/ns/mnt"),
    "ids": [os.getresuid(), os.getresgid(), os.getgroups()],
    "privileges": {key: status[key].strip() for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb", "NoNewPrivs")},
    "hidden": {f: os.listdir(f) for f in HIDDEN if os.path.isdir(f)},
    "interfaces": [name for _, name in socket.if_nameindex()],
    "reaches": [reaches(stub.getsockname()), reaches(("192.0.2.1", 80))],
    "environment": dict(os.environ),
    "package": ontheloop.__file__,
    "limits": [resource.getrlimit(resource.RLIMIT_NPROC)[1], os.statvfs("/tmp").f_blocks * os.statvfs("/tmp").f_frsize],
    "commits": [git("rev-parse", "HEAD"), git("rev-parse", "origin/main"), git("status", "--porcelain")],
}))
"""


def _box(command: str, **options: int) -> BoxResult:
    return command_box.run(command, repo=REPO_ROOT, commit="HEAD", **options)


@pytest.fixture(scope="module")
def report() -> dict:
    os.environ["BOX_TEST_MARKER"] = "stays-outside"
    try:
        result = _box(f"bin/venv-python - <<'EOF'\n{_REPORT}\nEOF")
    finally:
        del os.environ["BOX_TEST_MARKER"]
    assert (result.outcome, result.exit_code) == (RAN, 0), result
    return json.loads(result.output)


def test_the_command_can_write_only_in_its_copy(report: dict) -> None:
    assert report["copy_writable"] is True
    assert report["writable"] == []
    assert set(report["not_read_only"]) == {"/proc", "/tmp"}
    assert report["mount_namespace"] != os.readlink("/proc/self/ns/mnt")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8", check=True)
    assert report["commits"] == [head.stdout.strip(), head.stdout.strip(), ""]


def test_the_command_has_no_privileges(report: dict) -> None:
    assert report["ids"] == [[65534] * 3, [65534] * 3, []]
    privileges = dict(report["privileges"])
    assert privileges.pop("NoNewPrivs") == "1"
    assert {int(value, 16) for value in privileges.values()} == {0}


def test_the_command_sees_no_network_home_or_environment(report: dict) -> None:
    assert report["interfaces"] == ["lo"]
    assert report["reaches"] == [True, False]
    assert not any(report["hidden"].values()), report["hidden"]
    assert set(report["environment"]) - {"PWD", "SHLVL", "_"} == {"PATH", "HOME", "TMPDIR", "LANG", "PYTHONPATH"}


def test_processes_and_disk_are_limited(report: dict) -> None:
    assert report["limits"] == [512, 1024**3]


def test_the_repository_package_loads_from_the_copy(report: dict) -> None:
    assert report["package"].startswith("/tmp/copy/packages/")


def test_a_folder_of_the_checkout_names_the_same_packages() -> None:
    assert command_box._package_path(REPO_ROOT / "tests", "HEAD") == command_box._package_path(REPO_ROOT, "HEAD") != ""


def _git(*args: str) -> str:
    identity = ("-c", "user.name=box", "-c", "user.email=box@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *identity, *args], capture_output=True, encoding="utf-8", check=True).stdout.strip()


@pytest.mark.parametrize("kind", ["borrowed", "shallow"])
def test_borrowed_and_shallow_checkouts_work(tmp_path: Path, kind: str) -> None:
    source, first, second = tmp_path / "source", tmp_path / "first", tmp_path / "second"
    _git("init", "-q", "-b", "main", str(source))
    for message in ("one", "two"):
        _git("-C", str(source), "commit", "-q", "--allow-empty", "-m", message)
    if kind == "borrowed":
        _git("clone", "-q", "--shared", str(source), str(first))
        _git("clone", "-q", "--shared", str(first), str(second))
    else:
        _git("clone", "-q", "--depth", "1", source.as_uri(), str(second))
    result = command_box.run("git log --format=%s", repo=second, commit="HEAD")
    assert (result.outcome, result.exit_code) == (RAN, 0), result
    assert result.output.split() == (["two", "one"] if kind == "borrowed" else ["two"])
    assert result.commit == _git("-C", str(source), "rev-parse", "HEAD")


def test_exit_code_output_and_timeout_are_reported() -> None:
    failed = _box("echo out; echo err >&2; exit 7")
    assert (failed.outcome, failed.exit_code, failed.output) == (RAN, 7, "out\nerr\n")
    slow = _box("echo started; sleep 30 & sleep 30", timeout_s=1)
    assert (slow.outcome, slow.exit_code, slow.output) == (TIMED_OUT, None, "started\n")
    own_code = _box("exit 124", timeout_s=1)
    assert (own_code.outcome, own_code.exit_code) == (RAN, 124)
    for late in ("trap 'exit 0' TERM; sleep 30 & wait", "trap '' TERM; sleep 30"):
        caught = _box(late, timeout_s=1)
        assert (caught.outcome, caught.exit_code) == (TIMED_OUT, None), late
    loud = _box(f"head -c {command_box.OUTPUT_CAP + 1} /dev/zero")
    assert (loud.outcome, len(loud.output), loud.truncated) == (RAN, command_box.OUTPUT_CAP, True)


@pytest.mark.parametrize(
    ("said", "outcome", "exit_code"),
    [("timeout: sending signal TERM to command 'env'", TIMED_OUT, None), ("", RAN, 124)],
    ids=["stopped", "its-own-124"],
)
def test_only_the_limit_itself_makes_a_timeout(said: str, outcome: str, exit_code: int | None) -> None:
    script = 'import sys; print("ready"); print(sys.argv[1], file=sys.stderr); sys.exit(124)'
    result = command_box._collect([sys.executable, "-c", script, said], "c0", "ready")
    assert (result.outcome, result.exit_code) == (outcome, exit_code)


def test_a_commit_cannot_write_into_the_callers_virtual_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, venv = tmp_path / "repo", tmp_path / "venv"
    venv.mkdir()
    _git("init", "-q", "-b", "main", str(repo))
    (repo / ".venv").mkdir()
    (repo / ".venv" / "planted").write_text("from the commit", encoding="utf-8")
    _git("-C", str(repo), "add", "-f", ".venv/planted")
    _git("-C", str(repo), "commit", "-q", "-m", "tracks .venv")
    monkeypatch.setattr(command_box, "_python", lambda: (str(venv), "/usr/bin"))
    result = command_box.run("echo it ran", repo=repo, commit="HEAD")
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert list(venv.iterdir()) == []


@pytest.mark.parametrize(
    "protection",
    [
        '"$python" -I',
        "setpriv --reuid",
        "mount -n -o remount,bind,ro",
        'mount -n --move "$stage"',
        "mount -n -t tmpfs -o ro,size=4k,mode=755 hidden",
    ],
)
def test_nothing_runs_when_a_protection_fails(monkeypatch: pytest.MonkeyPatch, protection: str) -> None:
    assert protection in command_box._BUILD
    monkeypatch.setattr(command_box, "_BUILD", command_box._BUILD.replace(protection, "false " + protection))
    result = _box("echo it ran")
    assert (result.outcome, result.exit_code, result.output) == (UNAVAILABLE, None, "")
    assert result.reason


@pytest.mark.parametrize(
    ("euid", "sudo_exit", "prefix"),
    [(0, None, []), (1001, 0, ["sudo", "-n"]), (1001, 1, None)],
    ids=["root", "sudo", "neither"],
)
def test_each_kind_of_caller_gets_its_way_to_root(
    monkeypatch: pytest.MonkeyPatch, euid: int, sudo_exit: int | None, prefix: list[str] | None
) -> None:
    def sudo(argv: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        assert argv == ["sudo", "-n", "true"] and sudo_exit is not None
        return subprocess.CompletedProcess(argv, sudo_exit)

    monkeypatch.setattr(command_box.os, "geteuid", lambda: euid)
    monkeypatch.setattr(command_box.subprocess, "run", sudo)
    assert command_box._root_prefix() == prefix


def test_nothing_runs_when_a_helper_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang() -> None:
        raise subprocess.TimeoutExpired(["sudo", "-n", "true"], 60)

    monkeypatch.setattr(command_box, "_root_prefix", hang)
    result = _box("echo it ran")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8", check=True)
    assert (result.outcome, result.output, result.commit) == (UNAVAILABLE, "", head.stdout.strip())
    assert result.reason


def test_nothing_runs_without_root_or_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command_box, "_root_prefix", lambda: None)
    result = _box("echo it ran")
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert "sudo" in result.reason


@pytest.mark.parametrize("in_venv", [True, False])
def test_the_box_uses_the_callers_python(monkeypatch: pytest.MonkeyPatch, in_venv: bool) -> None:
    monkeypatch.setattr(command_box.sys, "base_prefix", "/opt/python")
    monkeypatch.setattr(command_box.sys, "prefix", "/work/.venv" if in_venv else "/opt/python")
    monkeypatch.setattr(command_box.sys, "executable", "/opt/python/bin/python3")
    expected = ("/work/.venv", "/tmp/copy/.venv/bin") if in_venv else ("", "/opt/python/bin")
    assert command_box._python() == expected


@pytest.mark.parametrize("commit", ["no-such-commit", "--all", "", "HEAD\0"])
def test_nothing_runs_for_an_unknown_commit(commit: str) -> None:
    result = command_box.run("echo it ran", repo=REPO_ROOT, commit=commit)
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert result.reason


@pytest.mark.parametrize("folder", ["missing", ".", "nul\0"])
def test_nothing_runs_without_a_repository(tmp_path: Path, folder: str) -> None:
    result = command_box.run("echo it ran", repo=tmp_path / folder, commit="HEAD")
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert result.reason


def test_nothing_runs_for_a_command_with_a_nul_character() -> None:
    result = _box("echo it ran\0")
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert result.reason


@pytest.mark.parametrize(
    "wrong", [{"command": 7}, {"command": None}, {"commit": 7}, {"commit": None}, {"repo": "."}, {"repo": None}]
)
def test_nothing_runs_for_an_input_of_the_wrong_type(wrong: dict[str, Any]) -> None:
    inputs: dict[str, Any] = {"command": "echo it ran", "repo": REPO_ROOT, "commit": "HEAD"} | wrong
    result = command_box.run(inputs.pop("command"), **inputs)
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert "must be text" in result.reason


@pytest.mark.parametrize("timeout_s", [0, -1, command_box.MAX_TIMEOUT_S + 1, math.inf, math.nan, 1.5, None, "60", True])
def test_nothing_runs_without_a_time_limit(timeout_s: Any) -> None:
    result = _box("echo it ran", timeout_s=timeout_s)
    assert (result.outcome, result.output) == (UNAVAILABLE, "")
    assert "timeout_s" in result.reason


def test_the_box_and_its_tests_are_boundary_files() -> None:
    patterns = _load_boundary_patterns()
    for path in ("scripts/session/command_box.py", "scripts/session/command_box", "tests/test_session_command_box.py"):
        assert any(pattern in path for pattern in patterns), path
