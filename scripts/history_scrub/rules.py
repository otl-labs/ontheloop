"""The history scrub's rule set, in git-filter-repo 2.47.0's --replace-text syntax (rec-5843).

Each rule is one line, regex:<pattern>==>[REDACTED:<CLASS>]. parse() reads a rules file exactly as filter-repo's
FilteringOptions.get_replace_text does and apply() substitutes exactly as its RepoFilter._tweak_blob (text rules) and
_tweak_commit/_tweak_tag (message rules) do, so what scan matches is what the rewrite replaces and verify can recompute
every rewritten blob and message. Category patterns come from src.sensitive_values; the AWS literal comes only from an
explicitly named profile through scripts.aws_identity.caller_arn. No value is ever printed: check names category and
file only, and write() puts the rules in a 0600 file outside any git working tree.
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

from src.sensitive_values import CLASSES, MARKER_FORMAT

CATEGORIES = {"aws_account_id": "ACCOUNT_ID", "personal_email": "FREEMAIL_ADDRESS", "neon_org_id": "NEON_ORG_ID"}
LITERAL_CATEGORY = "aws_account_id"
# git_filter_repo.py 2.47.0 line 1767: FilteringOptions.default_replace_text.
DEFAULT_REPLACEMENT = b"***REMOVED***"
# git_filter_repo.py 2.47.0 line 3821: a blob with a NUL byte in its first 8192 bytes is binary and left untouched.
BINARY_PROBE = 8192
_FLAG_LETTERS = ((re.IGNORECASE, "i"), (re.MULTILINE, "m"), (re.DOTALL, "s"), (re.VERBOSE, "x"))
_SEPARATOR = b"==>"


class RulesError(RuntimeError):
    """The rule set cannot be built, read or written; the message never carries a value."""


@dataclass(frozen=True)
class Rule:
    category: str
    pattern: bytes
    replacement: bytes
    regex: Optional["re.Pattern[bytes]"]

    def matches(self, data: bytes) -> bool:
        return self.regex.search(data) is not None if self.regex is not None else self.pattern in data


def marker(category: str) -> bytes:
    return MARKER_FORMAT.format(cls=CATEGORIES[category]).encode("ascii")


def _category_of(replacement: bytes) -> str:
    for category in CATEGORIES:
        if replacement == marker(category):
            return category
    return "unknown"


def _regex_rule(category: str, pattern: bytes) -> Rule:
    return Rule(category, pattern, marker(category), re.compile(pattern))


def literal_rule(literal: str) -> Rule:
    """A runtime literal of the literal category as a digit-bounded regex (a longer digit run never matches)."""
    if not re.fullmatch(r"[0-9]{12}", literal):
        raise RulesError(f"a {LITERAL_CATEGORY} literal must be twelve digits")
    return _regex_rule(LITERAL_CATEGORY, b"(?<![0-9])" + literal.encode("ascii") + b"(?![0-9])")


def class_rule(category: str) -> Rule:
    """A category whose shape is a src.sensitive_values class: its pattern with the row's flags written inline."""
    row = CLASSES.get(CATEGORIES[category])
    if row is None:
        raise RulesError(f"category {category}: class {CATEGORIES[category]} is undefined in src.sensitive_values")
    inline = "".join(letter for flag, letter in _FLAG_LETTERS if row.flags & flag)
    return _regex_rule(category, ((f"(?{inline})" if inline else "") + row.pattern).encode("utf-8"))


def aws_literals(profile: str) -> list[str]:
    """The caller account of `profile`, read through the one identity helper; a profile that would fall back to the
    default credential chain is refused (no ambient credentials)."""
    from scripts.aws_identity import caller_arn  # noqa: PLC0415
    from scripts.aws_profile import resolve_aws_profile  # noqa: PLC0415

    if not profile or resolve_aws_profile(profile) != profile:
        raise RulesError(f"profile {profile!r} would resolve to the default credential chain; name a self-sufficient one")
    try:
        parts = caller_arn(profile).split(":")
    except Exception as exc:  # noqa: BLE001 (any identity failure is a stop; only its type is printed)
        raise RulesError(f"caller-arn failed for profile {profile!r}: {type(exc).__name__}") from exc
    if len(parts) < 5 or not re.fullmatch(r"[0-9]{12}", parts[4]):
        raise RulesError("the caller ARN carries no account id")
    return [parts[4]]


def _refuse_inside_worktree(path: Path) -> None:
    parent = path.resolve().parent
    while not parent.exists():
        parent = parent.parent
    probe = subprocess.run(["git", "-C", str(parent), "rev-parse", "--show-toplevel"], capture_output=True, check=False)
    if probe.returncode == 0:
        raise RulesError(f"{path} is inside a git working tree; rules and literals live outside every repository")


def file_literals(path: Path) -> list[str]:
    """Extra literals of the literal category, one per line, from a file outside every working tree."""
    _refuse_inside_worktree(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def build(categories: Sequence[str], aws_profile: Optional[str] = None, literals_file: Optional[Path] = None) -> list[Rule]:
    rules: list[Rule] = []
    for category in categories:
        if category not in CATEGORIES:
            raise RulesError(f"unknown category {category}")
        if category != LITERAL_CATEGORY:
            rules.append(class_rule(category))
            continue
        literals = (aws_literals(aws_profile) if aws_profile else []) + (file_literals(literals_file) if literals_file else [])
        if not literals:
            raise RulesError(f"category {category} has no literal source (--aws-profile or --literals-file)")
        rules += [literal_rule(literal) for literal in dict.fromkeys(literals)]
    return rules


def emit(rules: Sequence[Rule]) -> bytes:
    lines = []
    for rule in rules:
        if rule.regex is None or b"\n" in rule.pattern or _SEPARATOR in rule.pattern + rule.replacement:
            raise RulesError(f"category {rule.category}: a rule must be a one-line regex without '==>'")
        lines.append(b"regex:" + rule.pattern + _SEPARATOR + rule.replacement + b"\n")
    return b"".join(lines)


def parse(data: bytes) -> list[Rule]:
    """git_filter_repo.py 2.47.0 lines 2328-2355 (get_replace_text), line for line; glob: rules are refused (unused)."""
    rules: list[Rule] = []
    for raw in io.BytesIO(data):
        line = raw.rstrip(b"\r\n")
        replacement = DEFAULT_REPLACEMENT
        if _SEPARATOR in line:
            line, replacement = line.rsplit(_SEPARATOR, 1)
        if line.startswith(b"glob:"):
            raise RulesError("glob: rules are not part of this rule set")
        if line.startswith(b"regex:"):
            rules.append(Rule(_category_of(replacement), line[6:], replacement, re.compile(line[6:])))
            continue
        if line.startswith(b"literal:"):
            line = line[8:]
        if line:
            rules.append(Rule(_category_of(replacement), line, replacement, None))
    return rules


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:BINARY_PROBE]


def apply(data: bytes, rules: Sequence[Rule], *, blob: bool = True) -> bytes:
    """Every literal rule in order, then every regex rule in order (git_filter_repo.py 2.47.0 lines 3823-3826 for a
    blob, 3941-3944 for a commit message and 4158-4161 for a tag message); a binary blob is returned unchanged."""
    if blob and is_binary(data):
        return data
    for rule in rules:
        if rule.regex is None:
            data = data.replace(rule.pattern, rule.replacement)
    for rule in rules:
        if rule.regex is not None:
            data = rule.regex.sub(rule.replacement, data)
    return data


def matched(data: bytes, rules: Sequence[Rule]) -> list[str]:
    """The categories whose rules match `data` (binary data included), in rule order, each once."""
    return list(dict.fromkeys(rule.category for rule in rules if rule.matches(data)))


def write(path: Path, rules: Sequence[Rule]) -> None:
    _refuse_inside_worktree(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(emit(rules))
    os.chmod(path, 0o600)


def read(path: Path) -> list[Rule]:
    try:
        return parse(path.read_bytes())
    except (OSError, re.error) as exc:
        raise RulesError(f"cannot read the rules file {path}: {type(exc).__name__}") from exc


def check(rules_path: Path, files: Sequence[Path]) -> int:
    rules = read(rules_path)
    leaked = False
    for target in files:
        categories = matched(target.read_bytes(), rules)
        for category in categories:
            print(f"LEAK category={category} file={target}")
        if not categories:
            print(f"NO_MATCH file={target}")
        leaked = leaked or bool(categories)
    return 1 if leaked else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.history_scrub.rules")
    sub = parser.add_subparsers(dest="command", required=True)
    checker = sub.add_parser("check", help="report which files a rule matches (category and file only, never a value)")
    checker.add_argument("--rules", type=Path, required=True)
    checker.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        return check(args.rules, args.files)
    except (RulesError, OSError) as exc:
        print(f"RULES ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
