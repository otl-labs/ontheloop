"""Equality proof of a history rewrite, and attribution of skips that appear only after it (rec-5843).

Rewrite mode compares refs/heads and refs/tags of --original and --rewritten: the same ref names, and per ref the commit
the map pairs with the original's (an annotated tag has none, so it fails), a tip tree equal to the original's with the
text rules applied and the same rev-list and first-parent counts; for every git-filter-repo commit-map pair the same
author, committer, encoding and other non-signature headers, the same tree shape, parents equal to the mapped originals,
the message equal to the message rules applied to the original, and every differing blob equal to the text rules applied
to the original (signature headers are ignored: a rewrite drops them).
Then the rewritten repository must scan clean. It prints every changed path and whether it is a deploy input, then
VERIFY OK (writing the commit map and the expected refs) or one VERIFY FAIL line per failure naming the commit and the
field. Values are never printed: a path or ref name that matches a rule is shown as its object id.

--skip-diff BEFORE AFTER --control DIR reads two junit reports and re-runs each test skipped only in AFTER in the
unrewritten control tree DIR, naming its cause: topology (skips there with the same reason), rewrite (passes there or
skips for another reason) or control_failed (fails there, or cannot be run there).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Sequence

from scripts.history_scrub import commit_map
from scripts.history_scrub import rules as rl
from scripts.history_scrub import scan as sc

SIGNATURE_HEADERS = frozenset({b"gpgsig", b"gpgsig-sha256", b"mergetag"})
STRUCTURE_HEADERS = frozenset({b"tree", b"parent"})
TREE_MODE = b"40000"
SUBMODULE_MODE = b"160000"
ZERO = "0" * 40
_COLLECTION_REASON = re.compile(r"'(Skipped: .*)'\)\s*$", re.DOTALL)


class VerifyError(RuntimeError):
    """Verify cannot run (a malformed input or a git failure); the message never carries a value."""


@dataclass
class Outcome:
    failures: list[str] = field(default_factory=list)
    changed: dict[str, bool] = field(default_factory=dict)
    rewritten: int = 0

    def fail(self, commit: str, name: str, where: str = "") -> None:
        self.failures.append(f"VERIFY FAIL commit={commit} field={name}" + (f" {where}" if where else ""))


def filter_repo_rows(path: Path) -> dict[str, str]:
    """git-filter-repo's commit-map ('old new' header, then '<old> <new>' per processed commit)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split() != ["old", "new"]:
        raise VerifyError(f"{path} line 1: not git-filter-repo's 'old new' header")
    rows: dict[str, str] = {}
    for number, line in enumerate(lines[1:], start=2):
        parts = line.split()
        if len(parts) != 2 or not all(re.fullmatch(r"[0-9a-f]{40}", part) for part in parts):
            raise VerifyError(f"{path} line {number}: not an '<old> <new>' row")
        rows[parts[0]] = parts[1]
    return rows


def deploy_inputs(root: Path) -> Callable[[str], bool]:
    """A path is a deploy input when it matches a Lambda-packaged pattern or a persona image build file or copy path."""
    from scripts.lambda_manifest import derive_lambda_file_patterns  # noqa: PLC0415
    from src.persona_hosts import load_pin  # noqa: PLC0415

    lambda_patterns = derive_lambda_file_patterns()
    if not lambda_patterns:
        raise VerifyError("no Lambda file pattern was derived; deploy inputs cannot be classified")
    pin = load_pin(root)
    patterns = (*lambda_patterns, *pin.files, *pin.copy)

    def is_input(path: str) -> bool:
        return any(path == p or (p.endswith("/") and path.startswith(p)) for p in patterns)

    return is_input


class Comparer:
    """Commit-pair comparison over one cat-file process per repository; tree and blob pairs are compared once."""

    def __init__(
        self,
        old: sc.CatFile,
        new: sc.CatFile,
        text_rules: Sequence[rl.Rule],
        message_rules: Sequence[rl.Rule],
        mask_rules: Sequence[rl.Rule],
        is_input: Callable[[str], bool],
    ) -> None:
        self.old, self.new = old, new
        self.text_rules, self.message_rules, self.mask_rules = text_rules, message_rules, mask_rules
        self.is_input = is_input
        self._trees: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self._blobs: set[tuple[str, str]] = set()

    def fresh(self) -> "Comparer":
        """The same readers and rules with empty pair caches."""
        return Comparer(self.old, self.new, self.text_rules, self.message_rules, self.mask_rules, self.is_input)

    def commit(self, old: str, new: str, mapping: dict[str, str], outcome: Outcome) -> None:
        old_headers, old_message = sc.split_object(self.old.read(old)[1])
        new_headers, new_message = sc.split_object(self.new.read(new)[1])
        old_parents = [mapping.get(sc.text(v), sc.text(v)) for k, v in old_headers if k == b"parent"]
        if old_parents != [sc.text(v) for k, v in new_headers if k == b"parent"]:
            outcome.fail(old, "parents")
        skipped = SIGNATURE_HEADERS | STRUCTURE_HEADERS
        old_meta = [(k, v) for k, v in old_headers if k not in skipped]
        new_meta = [(k, v) for k, v in new_headers if k not in skipped]
        for key in dict.fromkeys(k for k, _ in old_meta + new_meta):
            if [v for k, v in old_meta if k == key] != [v for k, v in new_meta if k == key]:
                outcome.fail(old, sc.text(key))
        if rl.apply(old_message, self.message_rules, blob=False) != new_message:
            outcome.fail(old, "message")
        self.tree(sc.text(sc.header(old_headers, b"tree")), sc.text(sc.header(new_headers, b"tree")), "", old, outcome)

    def tree(self, old_tree: str, new_tree: str, prefix: str, commit: str, outcome: Outcome) -> list[tuple[str, str]]:
        """Compare a tree pair once; return its changed blobs as (path below the tree, old blob id), so a pair met again
        at another path still records every changed path under that path."""
        if old_tree == new_tree:
            return []
        cached = self._trees.get((old_tree, new_tree))
        if cached is not None:
            for relative, old_id in cached:
                self._record(prefix + relative, old_id, outcome)
            return cached
        changed: list[tuple[str, str]] = []
        self._trees[(old_tree, new_tree)] = changed
        old_entries = list(sc.tree_entries(self.old.read(old_tree)[1]))
        new_entries = list(sc.tree_entries(self.new.read(new_tree)[1]))
        if [entry[:2] for entry in old_entries] != [entry[:2] for entry in new_entries]:
            outcome.fail(commit, "tree_shape", sc.located("path", prefix or "/", old_tree, self.mask_rules))
            return changed
        for (mode, name, old_id), (_, _, new_id) in zip(old_entries, new_entries):
            if old_id == new_id:
                continue
            relative = sc.text(name)
            if mode == TREE_MODE:
                below = self.tree(old_id, new_id, prefix + relative + "/", commit, outcome)
                changed += [(relative + "/" + path, blob) for path, blob in below]
            elif mode == SUBMODULE_MODE:
                outcome.fail(commit, "submodule", sc.located("path", prefix + relative, old_id, self.mask_rules))
            else:
                self.blob(old_id, new_id, prefix + relative, commit, outcome)
                changed.append((relative, old_id))
        return changed

    def _record(self, path: str, old_id: str, outcome: Outcome) -> str:
        where = sc.located("path", path, old_id, self.mask_rules)
        outcome.changed[where] = outcome.changed.get(where, False) or self.is_input(path)
        return where

    def blob(self, old_id: str, new_id: str, path: str, commit: str, outcome: Outcome) -> None:
        where = self._record(path, old_id, outcome)
        if (old_id, new_id) in self._blobs:
            return
        self._blobs.add((old_id, new_id))
        if rl.apply(self.old.read(old_id)[1], self.text_rules) != self.new.read(new_id)[1]:
            outcome.fail(commit, "blob", where)


def _count(repo: Path, sha: str, *extra: str) -> str:
    return sc.git(repo, "rev-list", "--count", *extra, sha).strip()


def _tip_tree(repo: Path, tip: str) -> str:
    return sc.git(repo, "rev-parse", f"{tip}^{{tree}}").strip()


def check_refs(original: Path, rewritten: Path, rows: dict[str, str], comparer: Comparer, outcome: Outcome) -> dict[str, str]:
    """Ref set, then per ref: the rewritten ref names the commit the map pairs with the original's (an annotated tag has no
    row, so one always fails: verify does not compare tag objects), its tip tree equals the original's with the text rules
    applied (a tip that holds a hit differs only by the rules; compared afresh per ref, so a shared tree pair is judged for
    each), and its rev-list and first-parent counts are equal."""
    old_refs, new_refs = dict(sc.refs(original)), dict(sc.refs(rewritten))
    for name in sorted(old_refs.keys() ^ new_refs.keys()):
        sha = old_refs.get(name) or new_refs[name]
        outcome.fail(sha, "ref_set", sc.located("ref", name, sha, comparer.mask_rules))
    for name in sorted(old_refs.keys() & new_refs.keys()):
        old_tip, new_tip = old_refs[name], new_refs[name]
        where = sc.located("ref", name, old_tip, comparer.mask_rules)
        probe = Outcome()
        comparer.fresh().tree(_tip_tree(original, old_tip), _tip_tree(rewritten, new_tip), "", old_tip, probe)
        if probe.failures:
            outcome.fail(old_tip, "tip_tree", where)
        if rows.get(old_tip) != new_tip:
            outcome.fail(old_tip, "target", where)
        if _count(original, old_tip) != _count(rewritten, new_tip):
            outcome.fail(old_tip, "count", where)
        if _count(original, old_tip, "--first-parent") != _count(rewritten, new_tip, "--first-parent"):
            outcome.fail(old_tip, "first_parent_count", where)
    return new_refs


def verify(
    original: Path,
    rewritten: Path,
    rows: dict[str, str],
    text_rules: Sequence[rl.Rule],
    message_rules: Sequence[rl.Rule],
    scan_rules: Sequence[rl.Rule],
    is_input: Callable[[str], bool],
) -> tuple[Outcome, dict[str, str]]:
    outcome = Outcome()
    mask_rules = [*text_rules, *message_rules, *scan_rules]
    with sc.CatFile(original) as old, sc.CatFile(rewritten) as new:
        comparer = Comparer(old, new, text_rules, message_rules, mask_rules, is_input)
        new_refs = check_refs(original, rewritten, rows, comparer, outcome)
        for commit in sc.git(original, "rev-list", "--branches", "--tags").split():
            target = rows.get(commit)
            if target is None or target == ZERO:
                outcome.fail(commit, "map")
            elif target != commit:
                outcome.rewritten += 1
                comparer.commit(commit, target, rows, outcome)
    for hit in sc.scan(rewritten, scan_rules).hits:
        commit = hit.where.split("=", 1)[1] if hit.where.startswith("commit=") else "-"
        outcome.fail(commit, f"scan_{hit.kind}", hit.where)
    return outcome, new_refs


def run_rewrite(args: argparse.Namespace) -> int:
    rows = filter_repo_rows(args.filter_repo_map)
    scan_rules = rl.build(sc.categories_of(args.categories), args.aws_profile, args.literals_file)
    text_rules, message_rules = rl.read(args.text_rules), rl.read(args.message_rules)
    outcome, new_refs = verify(
        args.original, args.rewritten, rows, text_rules, message_rules, scan_rules, deploy_inputs(args.root)
    )
    for where, is_input in sorted(outcome.changed.items()):
        print(f"CHANGED_PATH {where} deploy_input={'yes' if is_input else 'no'}")
    if outcome.failures:
        print("\n".join(outcome.failures))
        return 1
    map_rows, _, _ = commit_map.build(args.filter_repo_map, args.rewritten, args.map_out)
    args.expected_refs_out.write_text("".join(f"{sha} {name}\n" for name, sha in sorted(new_refs.items())), encoding="utf-8")
    inputs = sum(outcome.changed.values())
    print(
        f"VERIFY OK refs={len(new_refs)} rewritten_commits={outcome.rewritten} map_rows={map_rows} "
        f"changed_paths={len(outcome.changed)} deploy_inputs_changed={inputs}"
    )
    return 0


Case = tuple[str, str]


def junit_cases(path: Path) -> dict[Case, tuple[str, str]]:
    """(classname, name) -> (passed | skipped | failed, skip reason) for every testcase of a pytest junit report."""
    cases: dict[Case, tuple[str, str]] = {}
    for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314 (our own pytest report)
        key = (case.get("classname", ""), case.get("name", ""))
        skipped = case.find("skipped")
        if case.find("failure") is not None or case.find("error") is not None:
            cases[key] = ("failed", "")
        elif skipped is not None:
            reason = skipped.get("message", "")
            collection = _COLLECTION_REASON.search(skipped.text or "") if reason == "collection skipped" else None
            cases[key] = ("skipped", collection.group(1) if collection else reason)
        else:
            cases[key] = ("passed", "")
    return cases


def node_id(control: Path, key: Case) -> Optional[str]:
    """The node id of a junit case in `control`: the longest dotted classname prefix that is a test file there (a
    collection-level skip has an empty classname and the module path as its name)."""
    classname, name = key
    parts = classname.split(".") if classname else name.split(".")
    for end in range(len(parts), 0, -1):
        candidate = "/".join(parts[:end]) + ".py"
        if (control / candidate).is_file():
            return "::".join([candidate, *parts[end:], *([name] if classname else [])])
    return None


def control_result(control: Path, key: Case, report: Path) -> tuple[str, str]:
    nodeid = node_id(control, key)
    if nodeid is None:
        return ("failed", "")
    report.parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_ADDOPTS", "PYTEST_XDIST"))}
    argv = [sys.executable, "-m", "pytest", "-q", "-rs", f"--rootdir={control}", nodeid, f"--junitxml={report}"]
    subprocess.run(argv, cwd=control, env=env, capture_output=True, check=False)  # noqa: S603
    return junit_cases(report).get(key, ("failed", "")) if report.is_file() else ("failed", "")


def skip_diff(before: Path, after: Path, control: Path) -> int:
    before_cases, after_cases = junit_cases(before), junit_cases(after)
    new = [
        k
        for k, (status, _) in sorted(after_cases.items())
        if status == "skipped" and before_cases.get(k, ("",))[0] != "skipped"
    ]
    counts = {"topology": 0, "rewrite": 0, "control_failed": 0}
    for number, key in enumerate(new):
        status, reason = control_result(control, key, control / "logs" / "debug" / "skip-diff" / f"{number}.xml")
        if status == "skipped" and reason == after_cases[key][1]:
            cause = "topology"
        elif status in ("passed", "skipped"):
            cause = "rewrite"
        else:
            cause = "control_failed"
        counts[cause] += 1
        print(f"NEW_SKIP {node_id(control, key) or '::'.join(key)} cause={cause}")
    print(f"SKIP_DIFF new={len(new)} rewrite={counts['rewrite']} control_failed={counts['control_failed']}")
    return 1 if counts["rewrite"] + counts["control_failed"] else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.history_scrub.verify")
    parser.add_argument("--skip-diff", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    parser.add_argument("--control", type=Path)
    for name in ("original", "rewritten", "text-rules", "message-rules", "filter-repo-map", "map-out", "expected-refs-out"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--categories", nargs="+", default=list(rl.CATEGORIES))
    parser.add_argument("--aws-profile", default=None)
    parser.add_argument("--literals-file", type=Path, default=None)
    parser.add_argument("--root", type=Path, default=Path("."), help="the tree whose deploy inputs are classified")
    args = parser.parse_args(argv)
    needed = ("original", "rewritten", "text_rules", "message_rules", "filter_repo_map", "map_out", "expected_refs_out")
    try:
        if args.skip_diff:
            if args.control is None:
                raise VerifyError("--skip-diff needs --control")
            before, after = args.skip_diff
            return skip_diff(before, after, args.control)
        missing = [name for name in needed if getattr(args, name) is None]
        if missing:
            raise VerifyError(f"missing --{missing[0].replace('_', '-')}")
        return run_rewrite(args)
    except (VerifyError, rl.RulesError, sc.ScanError, commit_map.CommitMapError, OSError, ET.ParseError) as exc:
        print(f"VERIFY ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
