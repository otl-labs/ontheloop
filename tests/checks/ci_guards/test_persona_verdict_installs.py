"""Every pip line of persona-verdict.yml checks hashes against a requirements file that records one for each package."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
import yaml

from scripts.checks import _common
from scripts.checks.ci_guards import validate_persona_verdict_chain as v

ROOT = Path(_common.ROOT)
# pip, pip3 or pip3.N, quoted or with a path before it, then any options, then the verb
_PIP = re.compile(r"""\bpip(?:3(?:\.\d+)?)?["']?[ \t]+(?:[^\s;&|]+[ \t]+)*?((?:install|download)\b[^\n;&|)]*)""")
_FILE_PREFIX = re.compile(r'^"?\$\{?GITHUB_WORKSPACE\}?/main/')
_REQUIREMENT = re.compile(r"^(?:-r|--requirement=)(.+)$")


def pip_lines(workflow: dict) -> list[tuple[str, str]]:
    return [
        (name, "pip " + m.group(1).strip())
        for name, job in workflow["jobs"].items()
        for step in job.get("steps", [])
        for m in _PIP.finditer(str(step.get("run", "")).replace("\\\n", " "))
    ]


def problems(line: str, root: Path) -> list[str]:
    words = shlex.split(line, comments=True)
    out = [] if "--require-hashes" in words else ["no --require-hashes"]
    files = [words[i + 1] for i, w in enumerate(words[:-1]) if w in ("-r", "--requirement")]
    files += [m.group(1) for w in words if (m := _REQUIREMENT.match(w))]
    if not files:
        out.append("no requirements file")
    for name in files:
        text = (root / _FILE_PREFIX.sub("", name)).read_text(encoding="utf-8").replace("\\\n", " ")
        reqs = [ln.split(" #")[0] for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", "-"))]
        out.extend(f"{name}: {ln.split()[0]} has no hash" for ln in reqs if "--hash=sha256:" not in ln)
    return out


def test_every_install_checks_hashes() -> None:
    lines = pip_lines(yaml.safe_load((ROOT / v.VERDICT).read_text(encoding="utf-8")))
    assert {name for name, _ in lines} >= {"prepare", "wake", "keyprep", "run", "run-fallback", "smoke", "post"}
    assert {(name, line): problems(line, ROOT) for name, line in lines if problems(line, ROOT)} == {}


_HELD = "docker/persona/requirements-persona.txt"


def _named_in(run: str) -> list[str]:
    return [p for _, line in pip_lines({"jobs": {"j": {"steps": [{"run": run}]}}}) for p in problems(line, ROOT)]


@pytest.mark.parametrize(
    "run",
    [
        'pip install pyyaml -c "$GITHUB_WORKSPACE/main/requirements.txt"',
        f"pip install -r {_HELD}",
        "pip install --require-hashes -r requirements.txt",
        "pip3.12 install pyyaml",
        "pip --quiet install pyyaml",
        "pip --timeout 5 install pyyaml",
        "python -m pip -q download pyyaml",
        "pip \\\n  install pyyaml",
        '"$D/bin/pip" install pyyaml',
        f"pip install pyyaml  # --require-hashes -r {_HELD}",
    ],
)
def test_an_install_without_hashes_is_named(run: str) -> None:
    assert _named_in(run)


@pytest.mark.parametrize(
    "run",
    [
        f"pip install --require-hashes -r{_HELD}",
        f"pip install --require-hashes --requirement={_HELD}",
        f"pip install --require-hashes \\\n  -r {_HELD}",
        f"python -m pip --quiet download --require-hashes -r {_HELD}  # why",
    ],
)
def test_a_hash_checked_install_is_not_named(run: str) -> None:
    assert pip_lines({"jobs": {"j": {"steps": [{"run": run}]}}})
    assert _named_in(run) == []


def test_a_hash_in_a_comment_does_not_count(tmp_path: Path) -> None:
    (tmp_path / "r.txt").write_text("pyyaml==6.0  # --hash=sha256:00\n", encoding="utf-8")
    assert problems("pip install --require-hashes -r r.txt", tmp_path)


@pytest.mark.parametrize("job", ["prepare", "wake"])
@pytest.mark.parametrize(
    "run",
    [
        v.HASHED_INSTALL.replace("--require-hashes ", ""),
        v.HASHED_INSTALL + "\npip install pyyaml",
        "pip3 install pyyaml",
        "pip  install pyyaml",
        "python3 -m pip --quiet install pyyaml",
    ],
)
def test_prepare_and_wake_take_one_pip_line(job: str, run: str) -> None:
    live = yaml.safe_load((ROOT / v.VERDICT).read_text(encoding="utf-8"))["jobs"][job]
    assert not [p for p in v._job_problems(job, live) if "pip line" in p]
    (step,) = [s for s in live["steps"] if s.get("name") == "Install dependencies"]
    step["run"] = run
    assert [p for p in v._job_problems(job, live) if "pip line" in p]
