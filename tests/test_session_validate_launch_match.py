"""Classifier rows for the validate launch guard (rec-5695, docs/plans/PLAN-validate-launch-guard.yaml)."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.session import protected_action_shell, validate_launch_match
from scripts.session.validate_launch_match import decide

V = "bin/venv-python -m scripts.validate"
TRACKED: dict[str, Any] = {"run_in_background": True, "timeout": 7200000}
NONE: dict[str, Any] = {}


def _call(command: str, flags: dict[str, Any], tool: str = "Bash", sub: bool = False) -> str | None:
    hit = decide(tool, {"command": command, **flags}, sub)
    return hit.reason if hit else None


REFUSED = [
    ("D1", f"{V} > /tmp/full.log 2>&1 &", TRACKED, "Bash", False, "detached"),
    ("D2", f"nohup {V} > o 2>&1", NONE, "Bash", False, "detached"),
    ("D3", f"setsid nohup {V} > o 2>&1 & disown", TRACKED, "Bash", False, "detached"),
    ("D4", f'cd /repo && bash -c "{V} &"', NONE, "Bash", False, "detached"),
    ("D5", f"({V}) &", NONE, "Bash", False, "detached"),
    ("D6", f"screen -dm {V}", NONE, "Bash", False, "detached"),
    ("D7", "bin/venv-python scripts/validate.py &", NONE, "Bash", False, "detached"),
    ("U1", V, NONE, "Bash", False, "untracked"),
    ("U2", V, {"run_in_background": True}, "Bash", False, "untracked"),
    ("U3", V, {"run_in_background": True, "timeout": 1800000}, "Bash", False, "untracked"),
    ("U4", V, {"run_in_background": True, "timeout": "7200000"}, "Bash", False, "untracked"),
    ("U5", f"{V} --no-such-flag", NONE, "Bash", False, "untracked"),
    ("S1", V, TRACKED, "Bash", True, "subagent"),
    ("M1", V, TRACKED, "Monitor", False, "monitor"),
    ("P1", f"{V} --pre &", NONE, "Bash", False, "detached"),
    ("P2", f"nohup {V} --pre > o 2>&1", {"run_in_background": True}, "Bash", False, "detached"),
    ("D8", f"{V} > o 2>&1 &\necho started", TRACKED, "Bash", False, "detached"),
    ("D9", f"x=$({V} &)", NONE, "Bash", False, "detached"),
    ("D10", f"{V} &; echo started", NONE, "Bash", False, "detached"),
    ("D11", f"/usr/bin/setsid {V} > o 2>&1", TRACKED, "Bash", False, "detached"),
    ("U6", "bin/venv-python -mscripts.validate", NONE, "Bash", False, "untracked"),
    ("U7", "bin/venv-python -I -u scripts/validate.py", NONE, "Bash", False, "untracked"),
    ("U8", "bin/venv-python -um scripts.validate", NONE, "Bash", False, "untracked"),
    ("U9", f"{V} --pre && {V}", NONE, "Bash", False, "untracked"),
    ("D12", "bin/venv-python -Bm scripts.validate > o 2>&1 &", NONE, "Bash", False, "detached"),
    ("D13", f"coproc {V}", TRACKED, "Bash", False, "detached"),
    ("D14", f"""bash -c "bash -c '{V} &'" """, TRACKED, "Bash", False, "detached"),
    ("D15", f"""eval "bash -c '{V} &'" """, TRACKED, "Bash", False, "detached"),
    ("F1", "rg -n python scripts/validate.py", NONE, "Bash", False, "untracked"),
    ("P3", f"{V} --pre > o 2>&1 &\necho started", NONE, "Bash", False, "detached"),
]


@pytest.mark.parametrize(("row", "command", "flags", "tool", "sub", "reason"), REFUSED, ids=[r[0] for r in REFUSED])
def test_refused_launches(row: str, command: str, flags: dict[str, Any], tool: str, sub: bool, reason: str) -> None:
    assert _call(command, flags, tool, sub) == reason


ALLOWED = [
    ("A1", V, TRACKED, "Bash"),
    ("A2", f"{V} && {V.replace('scripts.validate', 'scripts.checks.validation_result')} --verify-head", TRACKED, "Bash"),
    ("A3", f"{V} 2>&1 | tail -40", TRACKED, "Bash"),
    ("A4", f"{V} --pre", NONE, "Bash"),
    ("A5", f"{V} --terraform-only", NONE, "Bash"),
    ("A6", "grep -rn scripts.validate scripts/ &", NONE, "Bash"),
    ("A7", 'git commit -m "run bin/venv-python -m scripts.validate later"', NONE, "Bash"),
    ("A8", """printf '%s' '{"command":"nohup bin/venv-python -m scripts.validate &"}' | cat""", NONE, "Bash"),
    ("A9", "bin/venv-python -m scripts.validate_something_else &", NONE, "Bash"),
    ("A10", f"{V} --pre", {"run_in_background": True}, "Bash"),
    ("A11", f"{V} --pre", NONE, "Monitor"),
    ("A12", "bin/venv-python -m ruff check scripts/validate.py", NONE, "Bash"),
    ("A13", "bin/venv-python -m pytest tests/test_validate.py -q", NONE, "Bash"),
    ("A14", "bin/venv-python -m mypy scripts/validate.py", NONE, "Bash"),
    ("A15", f"{V} --update-sloc-budgets", NONE, "Bash"),
    ("A16", 'bin/venv-python -c "import scripts.validate"', NONE, "Bash"),
    ("A17", 'bin/venv-python -Ic "import scripts.validate"', NONE, "Bash"),
    ("A18", f"{V} && cat <<'EOF'\nit's done\nEOF", TRACKED, "Bash"),
    ("A19", "git commit -F - <<'EOF'\nrun scripts.validate later, it's fine\nEOF", NONE, "Bash"),
]


@pytest.mark.parametrize(("row", "command", "flags", "tool"), ALLOWED, ids=[r[0] for r in ALLOWED])
def test_allowed_commands(row: str, command: str, flags: dict[str, Any], tool: str) -> None:
    assert _call(command, flags, tool) is None


def test_fast_path_skips_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("parsed")

    monkeypatch.setattr(protected_action_shell, "walk", boom)
    assert _call("ls -la", NONE) is None


def test_unparsable_command_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def bad(*_a: Any, **_k: Any) -> Any:
        raise ValueError("lexer")

    monkeypatch.setattr(protected_action_shell, "_tokenize", bad)
    monkeypatch.setattr(validate_launch_match, "_tokenize", bad)
    assert _call(V, NONE) == "unparsed"
    assert _call(f"{V} && bin/venv-python -m scripts.checks.validation_result --verify-head", NONE) == "unparsed"
    assert _call(f"{V} --pre", NONE) is None


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("bin/venv-python - scripts/validate.py", None),
        ("bin/venv-python --check-hash-based-pycs default scripts/validate.py", None),
        ("echo scripts.validate; bin/venv-python -m", None),
        ("bin/venv-python -W ignore -X dev -m scripts.validate", "untracked"),
        ("bin/venv-python other.py scripts/validate.py", None),
        ("bin/venv-python", None),
        ("echo scripts.validate; bin/venv-python -u", None),
        ("echo scripts.validate", None),
    ],
)
def test_interpreter_grammar_edges(command: str, reason: str | None) -> None:
    assert _call(command, NONE) == reason
