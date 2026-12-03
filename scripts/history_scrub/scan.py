"""Scan a repository's history for the rule set's categories (rec-5843; the entry point rec-5834 and rec-5844 name).

Reads every object the selected refs reach once (git rev-list --objects into one git cat-file --batch): blobs
(binary ones too, flagged binary=yes because git-filter-repo leaves them untouched), commit messages, author and
committer identities, tree entry names and annotated tag messages and taggers; plus every ref name. Prints category,
kind and location only (path, commit, tree, ref target or tag object; a path that itself matches is replaced by its
object id), never a value. Exit 0 clean (or hits without --fail-on-hit), 1 hits with --fail-on-hit, 2 cannot run.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Iterator, Optional, Sequence

from scripts.history_scrub import rules as rl

BRANCH_NAMESPACES = ("refs/heads/", "refs/tags/")
HEADER_SPLIT = 3


class ScanError(RuntimeError):
    """git failed or an object is missing; the message names the repository and step, never a value."""


@dataclass(frozen=True)
class Hit:
    category: str
    kind: str
    where: str
    binary: bool = False

    def line(self) -> str:
        return f"HIT category={self.category} kind={self.kind} {self.where}" + (" binary=yes" if self.binary else "")


@dataclass
class Report:
    refs: int = 0
    blobs: int = 0
    messages: int = 0
    hits: list[Hit] = field(default_factory=list)

    def summary(self) -> str:
        return f"SCAN refs={self.refs} blobs={self.blobs} messages={self.messages} hits={len(self.hits)}"

    def as_json(self) -> dict[str, Any]:
        hits = [{"category": h.category, "kind": h.kind, "where": h.where, "binary": h.binary} for h in self.hits]
        return {"refs": self.refs, "blobs": self.blobs, "messages": self.messages, "hits": hits}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise ScanError(f"git {args[0]} failed in {repo}")
    return done.stdout.decode("utf-8", "surrogateescape")


def text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


class CatFile:
    """One git cat-file --batch process for random object reads."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self._proc = subprocess.Popen(
            ["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )

    def read(self, sha: str) -> tuple[str, bytes]:
        assert self._proc.stdin is not None and self._proc.stdout is not None  # noqa: S101 (Popen with PIPE)
        self._proc.stdin.write(sha.encode("ascii") + b"\n")
        self._proc.stdin.flush()
        parts = self._proc.stdout.readline().split()
        if len(parts) != HEADER_SPLIT:
            raise ScanError(f"object {sha[:12]} is missing in {self.repo}")
        content = self._proc.stdout.read(int(parts[2]))
        self._proc.stdout.read(1)
        return text(parts[1]), content

    def close(self) -> None:
        if self._proc.stdin is not None:
            self._proc.stdin.close()
        self._proc.wait()

    def __enter__(self) -> "CatFile":
        return self

    def __exit__(
        self, kind: Optional[type[BaseException]], exc: Optional[BaseException], trace: Optional[TracebackType]
    ) -> None:
        self.close()


def objects(repo: Path, rev_args: Sequence[str]) -> Iterator[tuple[str, str, str, bytes]]:
    """(sha, type, rev-list path or '', content) for every object rev-list --objects reaches, each read once."""
    base = ["git", "-C", str(repo)]
    lister = subprocess.Popen([*base, "rev-list", "--objects", *rev_args], stdout=subprocess.PIPE)
    batch = "--batch=%(objectname) %(objecttype) %(objectsize) %(rest)"
    reader = subprocess.Popen([*base, "cat-file", batch], stdin=lister.stdout, stdout=subprocess.PIPE)
    assert lister.stdout is not None and reader.stdout is not None  # noqa: S101 (Popen with PIPE)
    lister.stdout.close()
    while header := reader.stdout.readline():
        parts = header.rstrip(b"\n").split(b" ", HEADER_SPLIT)
        if len(parts) < HEADER_SPLIT or parts[1] == b"missing":
            raise ScanError(f"an object rev-list listed is missing in {repo}")
        content = reader.stdout.read(int(parts[2]))
        reader.stdout.read(1)
        yield text(parts[0]), text(parts[1]), text(parts[3]) if len(parts) > HEADER_SPLIT else "", content
    if reader.wait() != 0 or lister.wait() != 0:
        raise ScanError(f"git rev-list or cat-file failed in {repo}")


def split_object(content: bytes) -> tuple[list[tuple[bytes, bytes]], bytes]:
    """A commit or tag object's headers (continuation lines joined) and its message."""
    head, _, message = content.partition(b"\n\n")
    headers: list[tuple[bytes, bytes]] = []
    for line in head.split(b"\n"):
        if line.startswith(b" ") and headers:
            headers[-1] = (headers[-1][0], headers[-1][1] + b"\n" + line[1:])
        else:
            key, _, value = line.partition(b" ")
            headers.append((key, value))
    return headers, message


def header(headers: list[tuple[bytes, bytes]], key: bytes) -> bytes:
    return b"\n".join(value for name, value in headers if name == key)


def tree_entries(content: bytes) -> Iterator[tuple[bytes, bytes, str]]:
    """(mode, name, sha) of each entry of a SHA-1 tree object."""
    pos = 0
    while pos < len(content):
        space = content.index(b" ", pos)
        nul = content.index(b"\0", space)
        yield content[pos:space], content[space + 1 : nul], content[nul + 1 : nul + 21].hex()
        pos = nul + 21


def located(label: str, name: str, sha: str, rules: Sequence[rl.Rule]) -> str:
    """'<label>=<name>', or 'object=<sha>' when the name itself matches a rule (a path or ref never prints a value)."""
    return f"object={sha}" if rl.matched(name.encode("utf-8", "surrogateescape"), rules) else f"{label}={name}"


def refs(repo: Path, all_refs: bool = False) -> list[tuple[str, str]]:
    rows = [line.split(" ", 1) for line in git(repo, "for-each-ref", "--format=%(objectname) %(refname)").splitlines()]
    return [(name, sha) for sha, name in rows if all_refs or name.startswith(BRANCH_NAMESPACES)]


def _object_hits(sha: str, kind: str, path: str, content: bytes, rules: Sequence[rl.Rule], report: Report) -> None:
    if kind == "blob":
        report.blobs += 1
        where = located("path", path, sha, rules)
        report.hits += [Hit(c, "blob", where, rl.is_binary(content)) for c in rl.matched(content, rules)]
    elif kind == "commit":
        report.messages += 1
        headers, message = split_object(content)
        report.hits += [Hit(c, "message", f"commit={sha}") for c in rl.matched(message, rules)]
        for role in ("author", "committer"):
            report.hits += [Hit(c, role, f"commit={sha}") for c in rl.matched(header(headers, role.encode()), rules)]
    elif kind == "tree":
        names = b"\n".join(name for _, name, _ in tree_entries(content))
        report.hits += [Hit(c, "path", f"object={sha}") for c in rl.matched(names, rules)]
    elif kind == "tag":
        report.messages += 1
        headers, message = split_object(content)
        report.hits += [
            Hit(c, "tag", f"object={sha}") for c in rl.matched(header(headers, b"tagger") + b"\n" + message, rules)
        ]


def scan(repo: Path, rules: Sequence[rl.Rule], *, all_refs: bool = False) -> Report:
    report = Report()
    selected = refs(repo, all_refs)
    report.refs = len(selected)
    for name, sha in selected:
        report.hits += [Hit(c, "ref", f"target={sha}") for c in rl.matched(name.encode("utf-8", "surrogateescape"), rules)]
    if selected:
        for sha, kind, path, content in objects(repo, ["--all"] if all_refs else ["--branches", "--tags"]):
            _object_hits(sha, kind, path, content, rules, report)
    return report


def categories_of(values: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(c for value in values for c in value.split(",") if c))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.history_scrub.scan")
    parser.add_argument("--repo", type=Path, default=Path("."))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--branches", action="store_true", help="refs/heads and refs/tags (the default)")
    mode.add_argument("--all-refs", action="store_true", help="every ref, refs/pull and refs/remotes included")
    parser.add_argument("--categories", nargs="+", default=list(rl.CATEGORIES))
    parser.add_argument("--aws-profile", default=None)
    parser.add_argument("--literals-file", type=Path, default=None)
    parser.add_argument("--fail-on-hit", action="store_true")
    parser.add_argument("--emit-rules", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        rules = rl.build(categories_of(args.categories), args.aws_profile, args.literals_file)
        if args.emit_rules is not None:
            rl.write(args.emit_rules, rules)
        report = scan(args.repo, rules, all_refs=args.all_refs)
    except (rl.RulesError, ScanError, OSError) as exc:
        print(f"SCAN ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for hit in report.hits:
        print(hit.line())
    print(report.summary())
    if args.json is not None:
        args.json.write_text(json.dumps(report.as_json(), indent=2) + "\n", encoding="utf-8")
    return 1 if args.fail_on_hit and report.hits else 0


if __name__ == "__main__":
    sys.exit(main())
