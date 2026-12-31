"""Which installs in CI take a package at a version this repository does not record, or a file whose hash it does not check.

Every `pip install` in a workflow or a local composite action must take each package at a version this repository
records: from a requirements file whose every line is `==`, or from a constraints file that names the package. A name in
neither installs whatever is newest that minute, and so does `--upgrade`. The local package has no version of its own;
the packages its pyproject.toml asks for, extras included, follow the rule.

`python3 -I scripts/ci/install_python.py [--venv DIR] SET` is the other form: SET is one of the script's own sets, written
out and last. Once both compiled files carry hashes, a pip install must check them too (unchecked_installs).

Read: the run: bodies of every workflow job and every .github/actions manifest, and the scripts/ci/*.sh files. An argument
that cannot be read as one of the forms above (a variable, a URL, a path) is refused, not skipped, and so are a line of a
requirements file that is neither a package nor a comment and a file that cannot be read. Each gap says what would fix it.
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
from scripts.ci.install_python import SETS, hashed

# `before` holds the options written between pip and install; they are judged with the rest.
_INSTALL_RE = re.compile(
    r"(?:\b|(?<=-m))pip(?:3(?:\.\d+)?)?[\"']?(?P<before>(?:\s+(?:--python\s+[^\s;&|-][^\s;&|]*|-[^\s;&|]+))*)"
    r"\s+install\b(?P<args>(?:[^\n;&|<>)]|\"[^\"\n]*\")*)"
)
# A call of scripts/ci/install_python.py: the checkout it is in, the virtual environment it creates and the set it installs.
_GAP = r"(?:[ \t]|\\\n)+"
_DIR = r"(?!-)(?:\"[^\"\n]*\"|'[^'\n]*'|\$\{\{[^}\n]*\}\}|\$\([^)\n]*\)|[^\s;&|\"'])+"
_CALL = rf"(?P<tree>[^\s\"']*/)?scripts/ci/install_python\.py[\"']?(?:{_GAP}--venv{_GAP}(?P<venv>{_DIR}))?"
INSTALLER_RE = re.compile(_CALL + r"(?:[ \t]+(?P<set>[^\s;&|]+)(?:[ \t]+(?P<extra>[^\s;&|<>()#`\"']+))?)?")
# A call that installs packages: its set is a known one other than uv, which installs the installer alone.
_HOLDS_PACKAGES = "|".join(name for name, chosen in SETS.items() if chosen.files or chosen.names)
INSTALLED_RE = re.compile(rf"""{_CALL}{_GAP}["']?(?:{_HOLDS_PACKAGES})(?=[\s;&|<>()`"']|$)""")


def set_name(token: str | None) -> str:
    """The set a call's word names, without the quotes or brackets the shell drops around it."""
    return (token or "").strip("\"'`()")


# A redirect and its target are not arguments of the command; quoted text is kept as written.
_REDIRECT_RE = re.compile(
    r"(?P<quoted>\"[^\"\n]*\"|'[^'\n]*')|(?:&|\b\d+)?(?:>>?|<)&?[ \t]*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s;&|()<>'\"]+)"
)
# A line that is only a comment: a `#` later in a line may sit inside quotes, and reading an install there only over-reports.
_COMMENT_RE = re.compile(r"^[ \t]*#.*$", re.MULTILINE)
# One exact version and nothing else: a wildcard, a variable, a second clause or an environment marker leaves it open.
_PINNED_LINE_RE = re.compile(r"(?P<name>[A-Za-z0-9][\w.-]*)(?:\[[\w.,\s-]*\])?={2,3}[\w.+!-]+(?:\s+--hash=\S+)*")
# A package whose version the line leaves open: ranges, a marker or neither. A URL or a path is not one.
_OPEN_LINE_RE = re.compile(
    r"(?P<name>[A-Za-z0-9][\w.-]*)\s*(?:\[[\w.,\s-]*\])?(?:[\s,]*(?:===?|[~!<>]=|[<>])\s*(?:\d+!)?[\w.*+-]+)*"
    r"\s*(?:;.*|(?:\s--hash=\S+)*)"
)
_NAME_RE = re.compile(r"[A-Za-z0-9][\w.-]*")
_LOCAL_RE = re.compile(re.escape(PACKAGE) + r"(?P<extras>\[[\w.,\s-]+\])?")
# Only a checkout folder named after the workspace variable is dropped; any other folder is part of the file's path.
_CHECKOUT_RE = re.compile(
    r"^(?:(?:\$\{?GITHUB_WORKSPACE\}?|\$\{\{\s*github\.workspace\s*\}\})/(?:[.\w-]+/)*?(?=requirements|docker/|packages/)|(?:\./)+)"
)
_BARE_FLAGS = frozenset({"--quiet", "-q", "--no-cache-dir", "--no-deps", "--no-index", "--disable-pip-version-check"})
_VALUE_FLAGS = frozenset({"--find-links", "--only-binary", "--python"})
_FILE_FLAGS = {"-r": "files", "--requirement": "files", "-c": "constraints", "--constraint": "constraints"}

_RECORD = (
    "no file of this repository records the version this pip install takes. Name the package with == in a requirements "
    "file and install with `-c` or `-r` that file, without --upgrade."
)
_REWRITE = "write the install with package names, `-r`, `-c`, the local package and the flags recorded_versions.py lists."
_FILE = "give the path, from the repository root, of a requirements file this repository tracks."
_EXACT = "give a requirements file of this repository whose every line is one package at one == version."
_LINE = "replace the line in that file with a package name and its == version."
_LOCAL = f"install {PACKAGE} with `-e`, with extras its pyproject.toml lists."
_SETS = f"name one set of scripts/ci/install_python.py: {', '.join(SETS)}."
_HASHES = "install with scripts/ci/install_python.py, which checks the recorded hash of every file it installs."
_ORDER = "write the call as scripts/ci/install_python.py [--venv DIR] SET."
_REPAIR = "repair the file so that it can be read."


class Gap(str):
    """One line that names what an install takes at no recorded version; remedy is the change that fixes that cause."""

    # Named slots are legal on a str subclass (str.__itemsize__ is 0); CPython refuses them for int, bytes and tuple.
    __slots__ = ("remedy",)
    remedy: str

    def __new__(cls, text: str, remedy: str) -> Gap:
        gap = super().__new__(cls, text)
        gap.remedy = remedy
        return gap


@dataclass
class Install:
    """One pip install, split into the arguments the rule judges."""

    files: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    editables: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)
    hashed: bool = False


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
        elif word == "--require-hashes":
            install.hashed = True
        elif word.startswith("-"):
            install.unread.extend([] if word in _BARE_FLAGS else [word])
        elif _NAME_RE.fullmatch(word):
            install.names.append(_normal(word))
        else:
            install.unread.append(word)
    return install


@functools.lru_cache(maxsize=None)
def _pins(root: Path, written: str) -> tuple[frozenset[str], frozenset[str]] | Gap:
    """(names pinned with ==, requirement lines that are not) of a tracked requirements file, or why it cannot be used."""
    path = (root / _CHECKOUT_RE.sub("", written, count=1)).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return Gap(f"{written} is not a tracked file", _FILE)
    try:
        # pip ends a comment line at its line break, whatever its last character is.
        text = _COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return Gap(f"{written} cannot be read", _REPAIR)
    pinned: set[str] = set()
    loose: set[str] = set()
    for line in text.replace("\\\n", " ").splitlines():
        entry = re.split(r"\s#", line, maxsplit=1)[0].strip()
        if not entry or entry.startswith(("#", "--hash")):
            continue
        match = _PINNED_LINE_RE.fullmatch(entry)
        if match:
            pinned.add(_normal(match["name"]))
        else:
            loose.add(entry)
    return frozenset(pinned), frozenset(loose)


def _local_needs(root: Path, extras: str) -> list[str] | None:
    """The distributions the local package's own metadata asks for, with the extras written as `[aws,github]`; None when
    it has no such extra."""
    project = tomllib.loads((root / PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = list(project["dependencies"])
    declared = {_normal(name): needs for name, needs in project.get("optional-dependencies", {}).items()}
    for extra in filter(None, map(str.strip, extras.strip("[]").split(","))):
        if _normal(extra) not in declared:
            return None
        wanted.extend(declared[_normal(extra)])
    return [_normal(match[0]) for need in wanted if (match := _NAME_RE.match(need))]


def gaps(arguments: str, root: Path) -> list[Gap]:
    """What one pip install would take at a version no tracked file records."""
    install = parse(arguments)
    found = [Gap(f"{word} is not a form this check reads", _REWRITE) for word in install.unread]
    if not (install.files or install.editables or install.names or install.unread):
        found.append(
            Gap("an install that names no package or file takes them from somewhere this check does not read", _REWRITE)
        )
    recorded: set[str] = set()
    for written in install.constraints:
        pins = _pins(root, written)
        if isinstance(pins, Gap):
            found.append(Gap(f"-c {pins}", pins.remedy))
        elif pins[1]:
            found.append(Gap(f"-c {written} is not a tracked file of exact versions", _EXACT))
        else:
            recorded |= pins[0]
    ranges: dict[str, str] = {}
    for written in install.files:
        pins = _pins(root, written)
        if isinstance(pins, Gap):
            found.append(Gap(f"-r {pins}", pins.remedy))
            continue
        recorded |= pins[0]
        for line in sorted(pins[1]):
            if match := _OPEN_LINE_RE.fullmatch(line):
                ranges[_normal(match["name"])] = written
            else:
                found.append(Gap(f"{line} in {written} is not a form this check reads", _LINE))
    found.extend(Gap(f"{name} from {written}", _RECORD) for name, written in sorted(ranges.items()) if name not in recorded)
    found.extend(Gap(name, _RECORD) for name in install.names if name not in recorded)
    for written in install.editables:
        local = _LOCAL_RE.fullmatch(_CHECKOUT_RE.sub("", written, count=1))
        needs = None if local is None else _local_needs(root, local["extras"] or "")
        if local is None:
            found.append(Gap(f"-e {written} is not the local package", _LOCAL))
        elif needs is None:
            found.append(Gap(f"-e {written} names an extra the local package does not have", _LOCAL))
        else:
            found.extend(Gap(f"{name} from {written}", _RECORD) for name in needs if name not in recorded)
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
    except (OSError, yaml.YAMLError, UnicodeDecodeError, AttributeError, TypeError):
        return None


def _bodies(root: Path) -> Iterator[tuple[str, str | None]]:
    """(where, shell text) of every step of every workflow job and local composite action, and of every scripts/ci/*.sh;
    the text is None for a file that cannot be read."""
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
        try:
            yield str(path.relative_to(root)), path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            yield str(path.relative_to(root)), None


def _commands(text: str) -> str:
    """The shell text without comment lines, line continuations and redirects."""
    shell = _COMMENT_RE.sub("", text).replace("\\\n", "  ")
    return _REDIRECT_RE.sub(lambda match: match["quoted"] or " ", shell)


def unrecorded_installs(root: Path) -> tuple[list[Gap], int]:
    """(one line per package or argument that no tracked file fixes, installs read)."""
    found: list[Gap] = []
    installs = 0
    for where, text in _bodies(root):
        if text is None:
            found.append(Gap(f"{where}: is not a file this check can read", _REPAIR))
            continue
        shell = _commands(text)
        for match in _INSTALL_RE.finditer(shell):
            installs += 1
            found.extend(Gap(f"{where}: {gap}", gap.remedy) for gap in gaps(f"{match['before']} {match['args']}", root))
        for match in INSTALLER_RE.finditer(shell):
            installs += 1
            if set_name(match["set"]) not in SETS:
                gap = f"{match['set']} is not a set install_python.py knows" if match["set"] else "a call that names no set"
                found.append(Gap(f"{where}: {gap}", _SETS))
            elif match["extra"]:
                found.append(Gap(f"{where}: {match['extra']} comes after the set", _ORDER))
    return found, installs


def unchecked_installs(root: Path) -> list[Gap]:
    """One line per pip install that takes recorded versions without checking file hashes; install_python.py checks them.

    Empty until the compiled files carry hashes."""
    if not hashed(root):
        return []
    return [
        Gap(f"{where}: an install that does not check the hash of the files it takes", _HASHES)
        for where, text in _bodies(root)
        for match in _INSTALL_RE.finditer(_commands(text or ""))
        if not parse(match["args"]).hashed and not gaps(f"{match['before']} {match['args']}", root)
    ]
