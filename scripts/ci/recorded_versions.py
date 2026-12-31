"""Which pip installs in CI take a package at a version this repository does not record.

Every `pip install` in a workflow or a local composite action must take each package at a version this repository
records: from a requirements file whose every line is `==`, or from a constraints file that names the package. A name in
neither installs whatever is newest that minute, and so does `--upgrade`. The local package has no version of its own;
the packages its pyproject.toml asks for, extras included, follow the rule.

Read: the run: bodies of every workflow job and every .github/actions manifest, and the scripts/ci/*.sh files. An argument
that cannot be read as one of the forms above (a variable, a URL, a path) is refused, not skipped, and so are an option
line inside a requirements file and a workflow or manifest that does not parse.
"""

from __future__ import annotations

import functools
import re
import shlex
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scripts.checks.deps.package_install import PACKAGE

# `before` holds the options written between pip and install; they are judged with the rest.
_INSTALL_RE = re.compile(
    r"(?:\b|(?<=-m))pip(?:3(?:\.\d+)?)?[\"']?(?P<before>(?:\s+(?:--python\s+[^\s;&|-][^\s;&|]*|-[^\s;&|]+))*)"
    r"\s+install\b(?P<args>(?:[^\n;&|<>)]|\"[^\"\n]*\")*)"
)
# A redirect and its target are not arguments of the command; quoted text is kept as written.
_REDIRECT_RE = re.compile(
    r"(?P<quoted>\"[^\"\n]*\"|'[^'\n]*')|(?:&|\b\d+)?(?:>>?|<)&?[ \t]*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|()<>'\"]+)"
)
# A line that is only a comment: a `#` later in a line may sit inside quotes, and reading an install there only over-reports.
_COMMENT_RE = re.compile(r"^[ \t]*#.*$", re.MULTILINE)
# One exact version and nothing else: a wildcard, a second clause or an environment marker leaves the version open.
_PINNED_LINE_RE = re.compile(r"(?P<name>[A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?==[^\s;*,]+(?:\s+--hash=\S+)*")
_NAME_RE = re.compile(r"[A-Za-z0-9][\w.-]*")
_LOCAL_RE = re.compile(re.escape(PACKAGE) + r"(?P<extras>\[[\w,-]+\])?")
# Only a checkout folder named after the workspace variable is dropped; any other folder is part of the file's path.
_CHECKOUT_RE = re.compile(
    r"^(?:(?:\$\{?GITHUB_WORKSPACE\}?|\$\{\{\s*github\.workspace\s*\}\})/(?:[.\w-]+/)*?(?=requirements|docker/|packages/)|(?:\./)+)"
)
_BARE_FLAGS = frozenset(
    {"--quiet", "-q", "--no-cache-dir", "--no-deps", "--no-index", "--require-hashes", "--disable-pip-version-check"}
)
_VALUE_FLAGS = frozenset({"--find-links", "--only-binary", "--python"})
_FILE_FLAGS = {"-r": "files", "--requirement": "files", "-c": "constraints", "--constraint": "constraints"}


@dataclass
class Install:
    """One pip install, split into the arguments the rule judges."""

    files: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    editables: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _split_value(word: str) -> list[str]:
    """`--constraint=x` as its two words, for the flags that take a value."""
    flag, separator, value = word.partition("=")
    takes_value = flag in _FILE_FLAGS or flag in _VALUE_FLAGS or flag == "--editable"
    return [flag, value] if separator and flag.startswith("--") and takes_value else [word]


def parse(arguments: str) -> Install:
    install = Install()
    try:
        written = shlex.split(arguments, comments=True)
    except ValueError:
        return Install(unread=[arguments.strip()])
    words = iter([part for word in written for part in _split_value(word)])
    for word in words:
        if word in _FILE_FLAGS:
            getattr(install, _FILE_FLAGS[word]).append(next(words, ""))
        elif word in ("-e", "--editable"):
            install.editables.append(next(words, ""))
        elif word in _VALUE_FLAGS:
            next(words, "")
        elif word.startswith("-"):
            install.unread.extend([] if word in _BARE_FLAGS else [word])
        elif _NAME_RE.fullmatch(word):
            install.names.append(_normal(word))
        else:
            install.unread.append(word)
    return install


@functools.lru_cache(maxsize=None)
def _pins(root: Path, written: str) -> tuple[frozenset[str], frozenset[str]] | None:
    """(names pinned with ==, requirement lines that are not) of a tracked requirements file, or None when there is none."""
    path = (root / _CHECKOUT_RE.sub("", written, count=1)).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return None
    pinned: set[str] = set()
    loose: set[str] = set()
    for line in path.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
        text = re.split(r"\s#", line, maxsplit=1)[0].strip()
        if not text or text.startswith(("#", "--hash")):
            continue
        match = _PINNED_LINE_RE.fullmatch(text)
        if match:
            pinned.add(_normal(match["name"]))
        else:
            loose.add(text)
    return frozenset(pinned), frozenset(loose)


def _local_needs(root: Path, extras: str) -> list[str] | None:
    """The distributions the local package's own metadata asks for, with the extras written as `[aws,github]`; None when
    it has no such extra."""
    project = tomllib.loads((root / PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = list(project["dependencies"])
    for extra in filter(None, extras.strip("[]").split(",")):
        if extra not in project.get("optional-dependencies", {}):
            return None
        wanted.extend(project["optional-dependencies"][extra])
    return [_normal(match[0]) for need in wanted if (match := _NAME_RE.match(need))]


def gaps(arguments: str, root: Path) -> list[str]:
    """What one pip install would take at a version no tracked file records."""
    install = parse(arguments)
    found = [f"{word} is not a form this check reads" for word in install.unread]
    if not (install.files or install.editables or install.names or install.unread):
        found.append("an install that names no package or file takes them from somewhere this check does not read")
    recorded: set[str] = set()
    for written in install.constraints:
        pins = _pins(root, written)
        if pins is None or pins[1]:
            found.append(f"-c {written} is not a tracked file of exact versions")
        else:
            recorded |= pins[0]
    ranges: dict[str, str] = {}
    for written in install.files:
        pins = _pins(root, written)
        if pins is None:
            found.append(f"-r {written} is not a tracked file")
            continue
        recorded |= pins[0]
        ranges |= {_normal(match[0]): written for line in pins[1] if (match := _NAME_RE.match(line))}
        found.extend(f"{line} in {written} is not a form this check reads" for line in sorted(pins[1]) if line.startswith("-"))
    found.extend(f"{name} from {written}" for name, written in sorted(ranges.items()) if name not in recorded)
    found.extend(name for name in install.names if name not in recorded)
    for written in install.editables:
        local = _LOCAL_RE.fullmatch(_CHECKOUT_RE.sub("", written, count=1))
        needs = None if local is None else _local_needs(root, local["extras"] or "")
        if local is None:
            found.append(f"-e {written} is not the local package")
        elif needs is None:
            found.append(f"-e {written} names an extra the local package does not have")
        else:
            found.extend(f"{name} from {written}" for name in needs if name not in recorded)
    return found


def _steps(path: Path) -> list[tuple[str, str]] | None:
    """(job::step, shell text) of every run: step of one workflow or action manifest; None when it is not in that shape."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        jobs = data.get("jobs") or {"runs": data.get("runs") or {}}
        return [
            (f"{job_id}::{step.get('name') or f'#{index}'}", step["run"] + "")
            for job_id, job in jobs.items()
            for index, step in enumerate(job.get("steps") or [])
            if step.get("run") is not None
        ]
    except (yaml.YAMLError, UnicodeDecodeError, AttributeError, TypeError):
        return None


def _bodies(root: Path) -> Iterator[tuple[str, str | None]]:
    """(where, shell text) of every step of every workflow job and local composite action, and of every scripts/ci/*.sh;
    the text is None for a workflow or manifest that cannot be read."""
    for path in [
        *sorted((root / ".github").glob("workflows/*.y*ml")),
        *sorted((root / ".github" / "actions").rglob("action.y*ml")),
    ]:
        steps = _steps(path)
        if steps is None:
            yield str(path.relative_to(root)), None
        for step, text in steps or []:
            yield f"{path.relative_to(root)}::{step}", text
    for path in sorted((root / "scripts" / "ci").glob("*.sh")):
        yield str(path.relative_to(root)), path.read_text(encoding="utf-8")


def unrecorded_installs(root: Path) -> tuple[list[str], int]:
    """(one line per package or argument that no tracked file fixes, pip installs read)."""
    found: list[str] = []
    installs = 0
    for where, text in _bodies(root):
        if text is None:
            found.append(f"{where}: is not a file this check can read")
            continue
        shell = _COMMENT_RE.sub("", text).replace("\\\n", "  ")
        shell = _REDIRECT_RE.sub(lambda match: match["quoted"] or " ", shell)
        for match in _INSTALL_RE.finditer(shell):
            installs += 1
            found.extend(f"{where}: {gap}" for gap in gaps(f"{match['before']} {match['args']}", root))
    return found, installs
