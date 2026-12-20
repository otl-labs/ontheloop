"""Verb egress-floor-container: the floor for a covered job that runs the persona image (rec-5549)

Run once as root right after the filter and the checkout (sudo python3 -I .../run.py egress-floor-container). It reuses
egress_floor.py's chains and fail-closed unit unchanged, adds the container variant's rules, leaves the container services
running with the Docker socket open to root alone (a unit drop-in, never daemon.json, which the filter's agent restores),
creates the internal network, pulls the pinned image by digest, installs the root launcher and its helpers with a hash
manifest, and writes the sudoers rule that lets the runner user run that launcher and nothing else. Then reads every piece
back as root. Stdlib only; rules, paths, ports, names and the subnet are module constants.
"""

from __future__ import annotations

import grp
import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from scripts.personas import egress_floor as base
from scripts.personas import egress_trees

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = "br-persona"
NETWORK = "persona-egress"
SUBNET = "172.31.250.0/24"
GATEWAY = "172.31.250.1"
PROXY_PORT = 18443
PROXY_USER = "persona-egress-proxy"
BRIDGE_IN = "EGRESS_BRIDGE_IN"
BRIDGE_FWD = "EGRESS_BRIDGE_FWD"
INSTALL_DIR = Path("/usr/local/lib/persona-egress")
INSTALLED = ("egress_launcher.py", "egress_proxy.py", "egress_container_probe.py", "egress_trees.py")
SNAPSHOT = "snapshot.json"
MANIFEST = "manifest.json"
DROPIN = Path("/etc/systemd/system/docker.socket.d/zz-egress-floor.conf")
DROPIN_TEXT = "[Socket]\nSocketMode=0600\nSocketUser=root\nSocketGroup=root\n"
DOCKER_SOCKET = "/var/run/docker.sock"
CONTAINERD_SOCKET = "/run/containerd/containerd.sock"
PYTHON = "/usr/bin/python3"
LAUNCHER = f"{INSTALL_DIR}/egress_launcher.py"
IO_FLAGS = ("log_input", "log_output", "log_stdin", "log_ttyin", "log_stdout", "log_stderr", "log_ttyout")
IO_NAMES = re.compile("|".join((*IO_FLAGS, "iolog_dir", "iolog_file", "log_servers")), re.IGNORECASE)
INCLUDE = re.compile(r"^\s*(@include|@includedir|#include|#includedir)\b", re.IGNORECASE)
STOCK_INCLUDES = ("@includedir /etc/sudoers.d", "#includedir /etc/sudoers.d")
STOCK_PLUGINS = ("Plugin sudoers_policy sudoers.so", "Plugin sudoers_io sudoers.so", "Plugin sudoers_audit sudoers.so")
SUDOERS_MAIN = Path("/etc/sudoers")
SUDOERS_D = Path("/etc/sudoers.d")
SUDO_CONF = Path("/etc/sudo.conf")
NSSWITCH = Path("/etc/nsswitch.conf")
SUDOERS_LINES = (
    "runner ALL=(ALL) !ALL\n"
    f"runner ALL=(root) NOPASSWD: {PYTHON} -I -S {LAUNCHER} probe\n"
    f"runner ALL=(root) NOPASSWD: {PYTHON} -I -S {LAUNCHER} run\n"
)
CONTAINER = "persona-egress-run"
TEARDOWN_UNIT = "persona-egress-teardown.service"
TEARDOWN_PATH = Path("/etc/systemd/system/persona-egress-teardown.service")
KILL_BOUND = 30
PULL_TIMEOUT = 300
PULL_ATTEMPTS = 3
PULL_BACKOFF = 10
DOCKERD_WAIT = 60
DOCKERD_POLL = 2
TAIL = 300
JOURNAL_LINES = 10
JOURNAL_CAP = 200
MIN_DOCKER_MAJOR = 26
IMAGE_FILE = "config/persona_image.yaml"
PROVIDERS = {
    "deepseek/": {
        "host": "api.deepseek.com:443",
        "key_variable": "DEEPSEEK_API_KEY",
        "base_variable": "DEEPSEEK_API_BASE",
        "auth": "bearer",
        "chat_path": "/chat/completions",
        "role": "primary",
    },
    "anthropic/": {
        "host": "api.anthropic.com:443",
        "key_variable": "ANTHROPIC_API_KEY",
        "base_variable": "ANTHROPIC_API_BASE",
        "auth": "x-api-key",
        "chat_path": "/v1/messages",
        "role": "warm_fetched_escape_hatch",
    },
}


def run(argv: Sequence[str], timeout: int = base.TIMEOUT) -> tuple[int, str, str]:
    try:
        done = subprocess.run(
            list(argv), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, type(exc).__name__, type(exc).__name__
    return done.returncode, done.stdout, done.stderr


def sh(argv: Sequence[str], timeout: int = base.TIMEOUT) -> tuple[int, str]:
    code, out, _ = run(argv, timeout)
    return code, out


def flat(text: str, cap: int) -> str:
    return text.replace("\r", " ").replace("\n", " ").strip()[-cap:]


def step(name: str, argv: Sequence[str], timeout: int = base.TIMEOUT, label: str = "") -> int:
    code, _, err = run(argv, timeout)
    if code != 0:
        print(f"EGRESS-FLOOR step={name}{label} FAIL rc={code} stderr={flat(err, TAIL)}")
    return code


def teardown_stops() -> list[list[str]]:
    mangle = [base.binary("iptables"), "-w", "-t", "mangle"]
    return [
        [*mangle, "-I", BRIDGE_IN, "1", "-i", BRIDGE, "-j", "DROP"],
        [base.binary("pkill"), "-KILL", "-u", PROXY_USER],
        [base.binary("timeout"), str(KILL_BOUND), base.binary("docker"), "kill", CONTAINER],
    ]


def teardown_text() -> str:
    stops = "".join(f"ExecStop=-{' '.join(argv)}\n" for argv in teardown_stops())
    return (
        "[Unit]\nDescription=Sever and kill the persona container and proxy when the filter agent stops\n"
        "BindsTo=agent.service\nAfter=agent.service\n\n"
        f"[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/true\n{stops}"
    )


def teardown_unit_ok() -> bool:
    shown = sh(["systemctl", "show", TEARDOWN_UNIT, "-p", "ActiveState", "-p", "BindsTo", "-p", "ExecStop"])[1]
    lines = shown.splitlines()
    entries = [line for line in lines if line.startswith("ExecStop=")]
    want = teardown_stops()
    if "ActiveState=active" not in lines or "BindsTo=agent.service" not in lines or len(entries) != len(want):
        return False
    return all(f"argv[]={' '.join(argv)} ;" in entry and "ignore_errors=yes" in entry for entry, argv in zip(entries, want))


def live_restore_observation() -> str:
    code, out = sh([base.binary("docker"), "info", "--format", "{{json .LiveRestoreEnabled}}"])
    value = out.strip()
    return value if code == 0 and value in ("true", "false") else "unknown"


def proxy_uid() -> int | None:
    try:
        return pwd.getpwnam(PROXY_USER).pw_uid
    except KeyError:
        return None


def floor_rules(uid: int) -> list[str]:
    rules = base.render_rules()["v4_floor"]
    reply = f"-A {base.FLOOR} -o {BRIDGE} -p tcp -m owner --uid-owner {uid} -m tcp --sport {PROXY_PORT} -j RETURN"
    at = rules.index(f"-A {base.FLOOR} -d 172.16.0.0/12 -j DROP")
    return [*rules[:at], reply, *rules[at:]]


def bridge_rules() -> dict[str, dict[str, list[str]]]:
    return {
        "v4": {
            BRIDGE_IN: [
                f"-A {BRIDGE_IN} -d {GATEWAY}/32 -p tcp -m tcp --dport {PROXY_PORT} -j RETURN",
                f"-A {BRIDGE_IN} -j DROP",
            ],
            BRIDGE_FWD: [f"-A {BRIDGE_FWD} -i {BRIDGE} -j DROP", f"-A {BRIDGE_FWD} -o {BRIDGE} -j DROP"],
        },
        "v6": {
            BRIDGE_IN: [f"-A {BRIDGE_IN} -j DROP"],
            BRIDGE_FWD: [f"-A {BRIDGE_FWD} -i {BRIDGE} -j DROP", f"-A {BRIDGE_FWD} -o {BRIDGE} -j DROP"],
        },
    }


def bridge_jumps() -> tuple[str, str]:
    return (f"-A INPUT -i {BRIDGE} -j {BRIDGE_IN}", f"-A FORWARD -j {BRIDGE_FWD}")


def network_argv() -> list[str]:
    return [
        base.binary("docker"), "network", "create", "--internal", "--ipv6=false", "--subnet", SUBNET, "--gateway", GATEWAY,
        "-o", f"com.docker.network.bridge.name={BRIDGE}", NETWORK,
    ]  # fmt: skip


def read_image_ref(root: Path = ROOT) -> tuple[str, str]:
    values: dict[str, str] = {}
    for line in (root / IMAGE_FILE).read_text(encoding="utf-8").splitlines():
        key, colon, value = line.partition(":")
        if colon and key in ("image", "digest") and key not in values:
            values[key] = value.split("#", 1)[0].strip().strip("\"'")
    if "image" not in values or not values.get("digest", "").startswith("sha256:"):
        raise ValueError(f"{IMAGE_FILE} has no image and digest lines")
    return values["image"], values["digest"]


def snapshot_text(image: str, digest: str, providers: dict[str, dict[str, str]] | None = None) -> str:
    rows = PROVIDERS if providers is None else providers
    roles = [row["role"] for row in rows.values()]
    if len(roles) != len(set(roles)):
        raise ValueError("two provider prefixes share a role")
    return json.dumps({"image": f"{image}@{digest}", "providers": rows}, sort_keys=True) + "\n"


def sha256_text(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest_text(snapshot: str, root: Path = ROOT) -> str:
    files = {name: sha256_text((root / "scripts" / "personas" / name).read_bytes()) for name in INSTALLED}
    files[SNAPSHOT] = sha256_text(snapshot.encode("utf-8"))
    return json.dumps({"files": files}, sort_keys=True) + "\n"


def _chains(tool: str, chains: dict[str, list[str]]) -> bool:
    ok = True
    for chain, rules in chains.items():
        ok = base._chain(tool, chain, rules) and ok
    return ok


def _jump_at(tool: str, rule: str) -> bool:
    mangle = base._tables(tool)
    spec = shlex.split(rule)
    parent = spec[1]
    check = [*mangle, "-C", parent, *spec[2:]]
    if sh(check)[0] == 0:
        sh([*mangle, "-D", parent, *spec[2:]])
    return sh([*mangle, "-I", parent, "1", *spec[2:]])[0] == 0


def install_files(snapshot: str, root: Path = ROOT, target: Path = INSTALL_DIR) -> bool:
    target.mkdir(mode=0o755, parents=True, exist_ok=True)
    os.chmod(target, 0o755)
    for name in INSTALLED:
        shutil.copyfile(root / "scripts" / "personas" / name, target / name)
        os.chmod(target / name, 0o644)
    (target / SNAPSHOT).write_text(snapshot, encoding="utf-8")
    (target / MANIFEST).write_text(manifest_text(snapshot, root), encoding="utf-8")
    for name in (SNAPSHOT, MANIFEST):
        os.chmod(target / name, 0o644)
    return all(os.stat(target / n).st_uid == 0 for n in (*INSTALLED, SNAPSHOT, MANIFEST))


def install_main_tree(root: Path = ROOT, target: Path = INSTALL_DIR) -> bool:
    """Root-held copy of main's tracked files at the run SHA; a failed copy leaves no trees/main and never fails the floor."""
    destination = target / "trees" / "main"
    try:
        shutil.rmtree(destination, ignore_errors=True)
        destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        os.chmod(destination.parent, 0o755)
        egress_trees.copy_tree(root, destination)
    except (OSError, ValueError) as exc:
        shutil.rmtree(destination, ignore_errors=True)
        print(f"MAIN-TREE-SKIPPED {type(exc).__name__}")
        return False
    return True


def write_sudoers() -> bool:
    pending = base.SUDOERS.with_name(base.SUDOERS.name + ".new")
    pending.write_text(SUDOERS_LINES, encoding="utf-8")
    os.chmod(pending, 0o440)
    if sh(["visudo", "-cf", str(pending)])[0] != 0:
        pending.unlink(missing_ok=True)
        return False
    os.replace(pending, base.SUDOERS)
    return True


def wait_dockerd() -> tuple[bool, str]:
    """Poll for a daemon answer up to DOCKERD_WAIT; on none print systemd's state and journal tail, return its Result."""
    begin = time.monotonic()
    while True:
        code, out, _ = run([base.binary("docker"), "version", "--format", "{{.Server.Version}}"])
        if code == 0 and out.strip():
            print(f"EGRESS-FLOOR dockerd answered after={int(time.monotonic() - begin)}s")
            return True, ""
        if time.monotonic() - begin >= DOCKERD_WAIT:
            break
        time.sleep(DOCKERD_POLL)
    shown = sh(
        ["systemctl", "show", "docker.service", "-p", "Result", "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts"]
    )[1]
    props = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    result = props.get("Result", "")
    print(
        f"EGRESS-FLOOR dockerd no-answer result={result} active={props.get('ActiveState', '')} "
        f"sub={props.get('SubState', '')} restarts={props.get('NRestarts', '')}"
    )
    journal = sh(["journalctl", "-u", "docker.service", "-n", str(JOURNAL_LINES), "--no-pager", "-o", "cat"])[1]
    for line in journal.splitlines()[-JOURNAL_LINES:]:
        print(f"EGRESS-FLOOR dockerd-journal {flat(line, JOURNAL_CAP)}")
    return False, result


def docker_restart() -> bool:
    DROPIN.parent.mkdir(parents=True, exist_ok=True)
    DROPIN.write_text(DROPIN_TEXT, encoding="utf-8")
    ok = step("daemon_reload", ["systemctl", "daemon-reload"]) == 0
    ok = step("stop", ["systemctl", "stop", "docker.service", "docker.socket"]) == 0 and ok
    starts = [
        step("socket_start", ["systemctl", "start", "docker.socket"]),
        step("service_start", ["systemctl", "start", "docker.service"]),
    ]
    answered, result = wait_dockerd()
    if not answered and result == "start-limit-hit":
        print("EGRESS-FLOOR dockerd reset-failed")
        starts = [
            step("reset_failed", ["systemctl", "reset-failed", "docker.service", "docker.socket"]),
            step("socket_start", ["systemctl", "start", "docker.socket"]),
            step("service_start", ["systemctl", "start", "docker.service"]),
        ]
        answered, _ = wait_dockerd()
    return ok and answered and not any(starts)


def pull_pinned(ref: str) -> bool:
    for attempt in range(1, PULL_ATTEMPTS + 1):
        if step("pull", [base.binary("docker"), "pull", ref], PULL_TIMEOUT, f" attempt={attempt}") == 0:
            return True
        if attempt < PULL_ATTEMPTS:
            time.sleep(PULL_BACKOFF)
    return False


def apply() -> bool:
    ok = sh(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", PROXY_USER])[0] in (0, 9)
    uid = proxy_uid()
    if uid is None:
        return False
    rules = base.render_rules()
    bridges = bridge_rules()
    ok = base._chain("iptables", base.FAIL, rules["v4_fail"]) and base._chain("iptables", base.FLOOR, floor_rules(uid)) and ok
    ok = base._chain("ip6tables", base.FLOOR, rules["v6_floor"]) and ok
    ok = _chains("iptables", bridges["v4"]) and _chains("ip6tables", bridges["v6"]) and ok
    ok = base._jump("iptables") and base._jump("ip6tables") and ok
    for tool in ("iptables", "ip6tables"):
        for jump in bridge_jumps():
            ok = _jump_at(tool, jump) and ok
    base.UNIT_PATH.write_text(base.unit_text(), encoding="utf-8")
    ok = step("daemon_reload", ["systemctl", "daemon-reload"]) == 0 and ok
    ok = step("unit_start", ["systemctl", "start", base.UNIT]) == 0 and ok
    TEARDOWN_PATH.write_text(teardown_text(), encoding="utf-8")
    ok = step("daemon_reload", ["systemctl", "daemon-reload"]) == 0 and ok
    ok = step("teardown_start", ["systemctl", "start", TEARDOWN_UNIT]) == 0 and ok
    ok = docker_restart() and ok
    image, digest = read_image_ref()
    docker = base.binary("docker")
    sh([docker, "network", "rm", NETWORK])
    ok = step("network_create", network_argv()) == 0 and ok
    ok = pull_pinned(f"{image}@{digest}") and ok
    ok = install_files(snapshot_text(image, digest)) and ok
    install_main_tree()
    return write_sudoers() and ok


def _rules(tool: str, chain: str) -> list[str]:
    return base._rules_of(tool, chain)


def ancestors_ok(path: str) -> bool:
    real = os.path.realpath(path)
    parts = Path(real).parents
    for item in (Path(real), *parts):
        try:
            info = os.stat(item)
        except OSError:
            return False
        if info.st_uid != 0 or info.st_mode & 0o022:
            return False
    return True


def _sys_path_dirs() -> list[str]:
    reply = sh([PYTHON, "-I", "-S", "-c", "import json,sys;print(json.dumps(sys.path))"])[1]
    try:
        return [p for p in json.loads(reply) if isinstance(p, str) and os.path.isdir(p)]
    except ValueError:
        return []


def docker_major(text: str) -> int:
    head = text.strip().split(".", 1)[0]
    return int(head) if head.isdigit() else 0


def _socket_ok(path: str, mode: int | None, strict_other: bool) -> bool:
    try:
        info = os.stat(path)
    except OSError:
        return False
    if info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o007:
        return False
    return not strict_other or mode is None or (info.st_mode & 0o777) == mode


def _gid0_clean() -> bool:
    try:
        return all(m == "root" for m in grp.getgrgid(0).gr_mem)
    except KeyError:
        return False


def _network_ok() -> bool:
    try:
        data = json.loads(sh([base.binary("docker"), "network", "inspect", NETWORK])[1])[0]
        config = data["IPAM"]["Config"][0]
        return bool(
            data["Internal"]
            and not data["EnableIPv6"]
            and config["Subnet"] == SUBNET
            and config["Gateway"] == GATEWAY
            and data["Options"]["com.docker.network.bridge.name"] == BRIDGE
        )
    except (ValueError, KeyError, IndexError, TypeError):
        return False


def _image_ok() -> bool:
    try:
        image, digest = read_image_ref()
    except (OSError, ValueError):
        return False
    out = sh([base.binary("docker"), "image", "inspect", "--format", "{{json .RepoDigests}}", f"{image}@{digest}"])[1]
    try:
        return f"{image}@{digest}" in json.loads(out)
    except (ValueError, TypeError):
        return False


def _install_ok() -> bool:
    try:
        manifest = json.loads((INSTALL_DIR / MANIFEST).read_text(encoding="utf-8"))["files"]
        return all(sha256_text((INSTALL_DIR / name).read_bytes()) == want for name, want in manifest.items()) and set(
            manifest
        ) == {
            *INSTALLED,
            SNAPSHOT,
        }
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _text_is(path: Path, want: str) -> bool:
    try:
        return path.read_text(encoding="utf-8") == want
    except OSError:
        return False


def _directives(path: Path) -> list[str] | None:
    """The file's lines without whole-line comments (#include and #includedir stay), or None when it cannot be read."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return None
    return [ln for ln in lines if not ln.lstrip().startswith("#") or INCLUDE.match(ln)]


def _sudoers_file_ok(path: Path, main: bool) -> bool:
    lines = _directives(path)
    if lines is None:
        return False
    for line in lines:
        if INCLUDE.match(line) and not (main and " ".join(line.split()) in STOCK_INCLUDES):
            return False
        if IO_NAMES.search(line):
            return False
    return True


def _sudo_conf_ok() -> bool:
    try:
        SUDO_CONF.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    lines = _directives(SUDO_CONF)
    if lines is None:
        return False
    return all(" ".join(ln.split()) in STOCK_PLUGINS for ln in lines if ln.split()[:1] and ln.split()[0].lower() == "plugin")


def _nsswitch_ok() -> bool:
    try:
        text = NSSWITCH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    for line in text.splitlines():
        name, sep, value = line.split("#", 1)[0].partition(":")
        if sep and name.strip().lower() == "sudoers" and value.split() != ["files"]:
            return False
    return True


def sudo_io_logging_off() -> bool:
    """No sudoers file but the drop-in names an I/O logging setting, no include beyond the stock one, no foreign plugin."""
    try:
        others = [e for e in sorted(SUDOERS_D.iterdir()) if e.name != base.SUDOERS.name]
        files = [(SUDOERS_MAIN, True), *((e, False) for e in others)]
        return all(_sudoers_file_ok(path, main) for path, main in files) and _sudo_conf_ok() and _nsswitch_ok()
    except Exception:  # noqa: BLE001 - the check never raises; any read problem is a refusal
        return False


def verify() -> list[tuple[str, bool]]:
    uid = proxy_uid()
    want = floor_rules(uid) if uid is not None else []
    bridges = bridge_rules()
    in_jump, fwd_jump = bridge_jumps()
    checks = [
        ("proxy_user", uid is not None),
        ("v4_floor", uid is not None and _rules("iptables", base.FLOOR) == want),
        ("v4_fail_closed", _rules("iptables", base.FAIL) == base.render_rules()["v4_fail"]),
        ("v6_floor", _rules("ip6tables", base.FLOOR) == base.render_rules()["v6_floor"]),
        ("v4_output_jump", base._first_output_rule("iptables") == f"-A OUTPUT -j {base.FLOOR}"),
        ("v6_output_jump", base._first_output_rule("ip6tables") == f"-A OUTPUT -j {base.FLOOR}"),
        ("exit_hook", base._hook_unit_ok()),
    ]
    for tool, key in (("iptables", "v4"), ("ip6tables", "v6")):
        for chain, rules in bridges[key].items():
            checks.append((f"{key}_{chain.lower()}", _rules(tool, chain) == rules))
        first_input = [r for r in base._run([*base._tables(tool), "-S", "INPUT"])[1].splitlines() if r.startswith("-A ")][:1]
        first_forward = [r for r in base._run([*base._tables(tool), "-S", "FORWARD"])[1].splitlines() if r.startswith("-A ")][
            :1
        ]
        checks.append((f"{key}_bridge_input_jump", first_input == [in_jump]))
        checks.append((f"{key}_bridge_forward_jump", first_forward == [fwd_jump]))
    checks += [
        ("docker_socket_root_only", _socket_ok(DOCKER_SOCKET, 0o600, True)),
        ("containerd_socket_root_only", _socket_ok(CONTAINERD_SOCKET, None, False) and _gid0_clean()),
        ("socket_dropin", _text_is(DROPIN, DROPIN_TEXT)),
        ("network", _network_ok()),
        ("image_digest", _image_ok()),
        ("install_hashes", _install_ok()),
        ("sudoers", _text_is(base.SUDOERS, SUDOERS_LINES)),
        ("sudo_io_logging_off", sudo_io_logging_off()),
        ("teardown_unit", teardown_unit_ok()),
        (
            "docker_version",
            docker_major(sh([base.binary("docker"), "version", "--format", "{{.Server.Version}}"])[1]) >= MIN_DOCKER_MAJOR,
        ),
        ("install_ancestors", ancestors_ok(str(INSTALL_DIR))),
        ("python_ancestors", ancestors_ok(PYTHON) and all(ancestors_ok(p) for p in _sys_path_dirs())),
    ]
    return checks


def banner() -> None:
    print("EGRESS-FLOOR docker " + sh([base.binary("docker"), "version", "--format", "{{.Server.Version}}"])[1].strip())
    print("EGRESS-FLOOR iptables " + sh([base.binary("iptables"), "-V"])[1].strip())


def main(argv: Sequence[str]) -> int:
    if os.geteuid() != 0:
        print("EGRESS-FLOOR FAIL not-root")
        return 1
    applied = apply()
    checks = [("apply", applied), *verify()]
    banner()
    print("EGRESS-FLOOR docker-live-restore " + live_restore_observation())
    return 0 if base.report(checks) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
