"""scripts.ci.range_replay on synthetic windows (main(argv) in-process for per-file coverage)."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from scripts.checks import _range_legs
from scripts.ci import range_replay as rr


def _no_timing(out: str) -> str:
    return "".join(line + "\n" for line in out.splitlines() if not line.startswith("TIMING "))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, list[str]]:
    repo = tmp_path / "r"
    (repo / "docs/contracts").mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "docs/contracts/full-tier-range.yaml").write_text(
        yaml.safe_dump({"range_legs": {"per_commit": ["pc"], "union": ["un"]}}), encoding="utf-8"
    )
    (repo / "requirements.txt").write_text("a\n", encoding="utf-8")
    shas: list[str] = []
    for i in range(3):
        (repo / "f").write_text(str(i), encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"c{i}")
        shas.append(_git(repo, "rev-parse", "HEAD"))
    return repo, shas


def _fake_run(red_in: set[str], red_names: dict[str, str]):
    """A leg runner: `pc` is red at the commits in red_in; `un` (union) is red when run at the window head."""

    def fake(root: Path, parent: str, commit: str, names: list[str], timeout: float):
        out: dict = {}
        for name in names:
            failed = []
            if name == "pc" and commit in red_in:
                failed = [red_names["pc"]]
            if name == "un" and commit in red_in:
                failed = [red_names["un"]]
            out[name] = {"failed": failed, "declaration": None, "failure_detail": None}
        return out

    return fake


def test_union_red_legs_green_on_synthetic_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, (c0, c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)
    head = c2

    def fake(root, parent, commit, names, timeout):
        union_run = set(names) >= {"pc", "un"}
        failed_pc = ["scope: union hides"] if union_run and commit == head else []
        return {n: {"failed": failed_pc if n == "pc" else [], "declaration": None, "failure_detail": None} for n in names}

    monkeypatch.setattr(_range_legs, "_run_leg", fake)
    assert rr.main(["--union", "--window", f"{c0}..{c2}"]) == 1
    out = capsys.readouterr().out
    assert _no_timing(out).startswith(f"RED {c0[:8]}..{c2[:8]} pc scope: union hides")
    assert rr.main(["--window", f"{c0}..{c2}"]) == 0
    assert _no_timing(capsys.readouterr().out) == ""


def test_legs_label_prefix_and_commit_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, (c0, c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(_range_legs, "_run_leg", _fake_run({c1}, {"pc": "real red", "un": "head red"}))
    assert rr.main(["--window", f"{c0}..{c2}"]) == 1
    assert _no_timing(capsys.readouterr().out).strip() == f"RED {c0[:8]}..{c2[:8]} pc [range leg {c1[:8]}] real red"


def test_residual_attributed_red_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, (c0, c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(_range_legs, "_run_leg", _fake_run({c1}, {"pc": "dep skew", "un": "x"}))
    (repo / "requirements.txt").write_text("b\n", encoding="utf-8")
    assert rr.main(["--window", f"{c0}..{c2}"]) == 0
    assert _no_timing(capsys.readouterr().out).startswith("RESIDUAL ")


def test_setup_failure_is_a_red_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, (c0, _c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)

    def refuse(*_a: object, **_k: object):
        raise _range_legs.LegSetupError("no clone")

    monkeypatch.setattr(_range_legs, "_run_leg", refuse)
    assert rr.main(["--window", f"{c0}..{c2}"]) == 1
    assert "setup failed: no clone" in capsys.readouterr().out


def test_window_parsing_newest_and_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, (c0, c1, c2) = _repo(tmp_path)
    assert rr.parse_windows(repo, [f"{c0[:8]}..{c2[:8]}"], [], None) == [(c0, c2)]
    assert rr.parse_windows(repo, [], [2], None) == [(c0, c2)]
    wf = tmp_path / "w.txt"
    wf.write_text(f"# c\n\n{c2} {c1}\n", encoding="utf-8")
    assert rr.parse_windows(repo, [], [], str(wf)) == [(c1, c2)]
    wf.write_text("one\n", encoding="utf-8")
    with pytest.raises(ValueError, match="head prev"):
        rr.parse_windows(repo, [], [], str(wf))
    with pytest.raises(ValueError, match="P..H"):
        rr.parse_windows(repo, ["nodots"], [], None)
    monkeypatch.chdir(repo)
    assert rr.main([]) == 2
    assert rr.main(["--window", "bad"]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_timing_line_per_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, (c0, c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(_range_legs, "_run_leg", _fake_run(set(), {"pc": "", "un": ""}))
    assert rr.main(["--window", f"{c0}..{c2}", "--window", f"{c0}..{c1}"]) == 0
    lines = capsys.readouterr().out.splitlines()
    pattern = r"TIMING [0-9a-f]{8}\.\.[0-9a-f]{8} legs=\d+ union=\d+"
    assert len(lines) == 2 and all(re.fullmatch(pattern, line) for line in lines)
    assert lines[0].startswith(f"TIMING {c0[:8]}..{c2[:8]} ")
    assert rr.main(["--union", "--window", f"{c0}..{c2}"]) == 0
    assert re.fullmatch(r"TIMING \S+ legs=0 union=\d+", capsys.readouterr().out.strip())

    monkeypatch.undo()
    monkeypatch.chdir(repo)

    def slow_clone(*_a: object, **_k: object):
        time.sleep(1.1)
        raise _range_legs.LegSetupError("slow clone")

    monkeypatch.setattr(_range_legs, "_prepare_leg_tree", slow_clone)
    rr.main(["--window", f"{c0}..{c2}"])
    out = capsys.readouterr().out
    match = re.search(r"TIMING \S+ legs=(\d+) union=(\d+)", out)
    assert match is not None and int(match.group(1)) >= 2 and "setup failed: slow clone" in out


def test_union_runs_get_the_long_timeout_and_legs_the_leg_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, (c0, _c1, c2) = _repo(tmp_path)
    monkeypatch.chdir(repo)
    seen: list[tuple[tuple[str, ...], float]] = []

    def fake(root, parent, commit, names, timeout):
        seen.append((tuple(names), timeout))
        return {n: {"failed": [], "declaration": None, "failure_detail": None} for n in names}

    monkeypatch.setattr(_range_legs, "_run_leg", fake)
    assert rr.main(["--window", f"{c0}..{c2}"]) == 0
    assert seen[0] == (("un",), rr.UNION_TIMEOUT_S)
    assert all(t == _range_legs.LEG_TIMEOUT_S for names, t in seen[1:] if names == ("pc",))
