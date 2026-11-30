"""Launcher, shell-word and command-string forms never hide a protected command (rec-5786, rec-5131)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.session import protected_action_match as match

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = yaml.safe_load((ROOT / "docs/contracts/protected-actions.yaml").read_text(encoding="utf-8"))
CWD = "/home/user/ontheloop"
T = "/root/.claude/projects/p/s.jsonl"
TF = "terraform -chdir=terraform/personal apply"
AWS = "aws secretsmanager get-secret-value --secret-id /secret/x"
ENTRY = "scripts/ci/neon_api_key.sh"


def hits(command: str, ambient: str = "agent_platform") -> list[match.Hit]:
    return match.classify(command, CONTRACT, ambient, CWD)


def pairs(command: str) -> set[tuple[str, str]]:
    return {(h.cls, h.target) for h in hits(command)}


LAUNCHERS = [
    "setsid {c}",
    "setsid -f {c}",
    "taskset -c 0 {c}",
    "taskset 1 {c}",
    "flock l {c}",
    "flock -n /tmp/l {c}",
    "chrt -f 1 {c}",
    "unshare -m {c}",
    "nsenter -t 1 {c}",
    "systemd-run --user {c}",
    "doas {c}",
    "runuser -u x {c}",
    "setpriv --reuid 1 {c}",
    "chroot / {c}",
    "stdbuf -oL setsid {c}",
    "nohup nice setsid {c}",
    "echo x && setsid {c}",
    "then {c}",
    "{{ {c}; }}",
    "! {c}",
    "if true; then {c}; fi",
    "while true; do {c}; done",
    "coproc {c}",
    "unbuffer {c}",
    "pkexec {c}",
    "strace -f {c}",
    "ltrace {c}",
    "valgrind {c}",
    "cgexec -g cpu:x {c}",
    "numactl --cpunodebind 0 {c}",
    "caffeinate {c}",
    "screen -dm {c}",
    "daemonize {c}",
    "busybox setsid {c}",
    "firejail {c}",
    "proxychains {c}",
    "torsocks {c}",
    "trickle {c}",
    "faketime now {c}",
    "fakeroot {c}",
    "catchsegv {c}",
    "dumb-init {c}",
    "direnv exec . {c}",
    "uv run {c}",
    "poetry run {c}",
    "npx {c}",
    "gdb --args {c}",
    "builtin exec {c}",
    "chrt -r 1 {c}",
    "bash -c 'setsid {c}'",
    "bash -euo pipefail -c '{c}'",
    "setsid bash -c '{c}'",
]


@pytest.mark.parametrize("template", LAUNCHERS)
def test_launcher_does_not_hide_a_protected_command(template: str) -> None:
    assert ("tf-state-change", "personal") in pairs(template.format(c=TF)), template
    assert ("secret-read", "/secret/x") in pairs(template.format(c=AWS)), template


def test_known_limits_stay_unclassified() -> None:
    for command in (
        f"tmux new -d '{TF}'",
        f"parallel ::: '{TF}'",
        f"at now <<< '{TF}'",
        f"echo '{TF}' | bash",
    ):
        assert pairs(command) == set(), command
    assert ("tf-state-change", "personal") in pairs(f"aws-vault exec p -- {TF}")
    assert hits(f"aws-vault exec p -- {TF}")[0].found_after == "aws-vault"


@pytest.mark.parametrize(
    "command",
    [
        f"su -c '{TF}'",
        f"su x -c '{TF}'",
        f"script -qc '{TF}'",
        f"flock l -c '{TF}'",
        f"env -S '{TF}'",
        f"env --split-string='{TF}'",
        f"ksh -c '{TF}'",
        f"fish -c '{TF}'",
        f"env su -c '{TF}'",
        f"env -i su -c '{TF}'",
        f"flock /tmp/python.lock -c '{TF}'",
        f"setsid flock /tmp/python3.lock -c '{TF}'",
    ],
)
def test_command_string_to_any_program_is_classified(command: str) -> None:
    assert ("tf-state-change", "personal") in pairs(command)


@pytest.mark.parametrize("shell", ["bash", "sh"])
def test_here_string_to_a_shell_is_classified(shell: str) -> None:
    assert ("tf-state-change", "personal") in pairs(f"{shell} <<< '{TF}'")
    assert ("secret-read", "/secret/x") in pairs(f"{shell} <<< '{AWS}'")


def test_shell_words_do_not_hide_an_entry_point() -> None:
    secret = ("secret-read", "/secret/neon-api-key")
    assert secret in pairs(f"{{ bash {ENTRY}; }}")
    assert secret in pairs(f"if true; then bash {ENTRY}; fi")
    assert secret in pairs(f"bash -euo pipefail {ENTRY} check")


def test_nested_parse_error_fails_closed() -> None:
    with pytest.raises(ValueError):
        hits(f"su -c '{TF} \"x'")
    with pytest.raises(ValueError):
        hits("bash <<< 'unterminated")


def test_plain_mentions_stay_unclassified() -> None:
    for command in (
        f"git commit -m '{TF}'",
        f"git log -S '{TF}'",
        "grep terraform x",
        "cd terraform/personal && grep -n terraform main.tf",
        f"shellcheck -s bash {ENTRY}",
        f"grep -n 'bash' {ENTRY}",
        f"echo '{TF}'",
        f"grep --count '{TF}' f",
        "grep aws ./s3",
        "rg -n 'aws secretsmanager get-secret-value' docs",
        f"cat {ENTRY}",
    ):
        assert pairs(command) == set(), command


def test_unquoted_mentions_carry_the_self_serve_fix() -> None:
    echo = hits(f"echo {TF}")
    assert echo and all(h.found_after == "echo" for h in echo)
    assert any(h.cls == "tf-state-change" for h in echo)
    grep_c = hits(f"grep -c '{TF}' f")
    assert grep_c and grep_c[0].found_after == "grep -c"
    unquoted = hits(f"grep -rn {AWS} .")
    assert unquoted and unquoted[0].cls == "secret-read" and unquoted[0].found_after == "grep"
    assert pairs(f"echo '{TF}'") == set()
    assert pairs(f"grep --count '{TF}' f") == set()
    assert pairs("grep -rn 'aws secretsmanager get-secret-value' .") == set()
    assert pairs("grep -rn aws ./secretsmanager") == set()


def tamper(command: str) -> str | None:
    return match.tamper_message("Bash", {"command": command}, T, "/root", "/work")


@pytest.mark.parametrize(
    "command",
    [
        f"nohup echo x > {T}",
        f"env echo x > {T}",
        f"setsid rm {T}",
        f"taskset 1 sed -i d {T}",
        f"if true; then rm {T}; fi",
        f"su -c 'rm {T}'",
        f"env su -c 'rm {T}'",
    ],
)
def test_launcher_does_not_hide_a_transcript_write(command: str) -> None:
    assert tamper(command), command


def test_write_word_in_a_transcript_read_is_refused() -> None:
    for command in (f"grep -n rm {T}", f"grep -n 'tee' {T}", f'grep -c "it\'s" {T}'):
        assert tamper(command), command
    for command in (f"cat {T} | grep rm", f"tail -5 {T}", f"grep -n remove {T}", f'grep --count "it\'s" {T}'):
        assert tamper(command) is None, command
