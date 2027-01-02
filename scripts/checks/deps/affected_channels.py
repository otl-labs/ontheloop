"""Recall channels for the --pre affected-set derivation (Decision 135's strictly-additive union).

Sibling of affected_tests.py, which owns the derivation and the cap; this module owns the
channels added to close the measured "no-edge" escape class -- 32 of 32 mechanically classified
post-merge escapes in the 60-day window were `no-edge` (the diff-aware selection had no edge to
follow at all) and 0 were `capped`, so the gap is in the channels, never the budget.

  * EXTRA-TREE .py CANDIDATES (is_extra_tree_py) -- a changed .py outside every declared source
    and test root (setup.py, .claude/hooks/*.py, .claude/statusline.py) is invisible to the import graph AND
    was skipped outright by the data-edge candidate filter, so it selected ZERO tests. Its
    mirror tests do quote its basename (tests/test_edit_scope_guard.py literally contains
    "edit_scope_guard.py"), so admitting it as a data-edge candidate is all that is needed.
  * PROSE-MENTION EDGES (mention_pattern) -- a word-boundary basename occurrence ANYWHERE in a
    test's text (docstring, comment, prose) counts, not only a whole quoted string. The
    quoted-string requirement is what made the rec-2548 cluster escape: the test that reads
    source_registry.yaml names it only in a docstring.
  * DIRECTORY-REFERENCE EDGES (new_file_reference_dirs / directory_reference_pattern) -- a file
    that did not exist before cannot be quoted anywhere, so every precise channel is empty BY
    CONSTRUCTION for an addition. The tests that will exercise it are the validators' mirror
    tests that glob-scan the containing directory, and those reference the DIRECTORY. DELETIONS
    ride the same channel for the same reason -- a retired file changes what a glob-scanning
    validator observes exactly as much as a new one does, and the precise channels reach only
    the tests that still name the departed path, never the ones that name its directory
    (measured: retiring one .github/workflows/*.yml selected 2 test modules where adding one
    selected 16). Its precision guarantees, in BOTH the plain-literal ("docs/contracts") and the
    pathlib segment-join ("docs" / "contracts") spellings: a reference to a SPECIFIC FILE inside
    the directory is not a reference to the directory, and neither is a nested sibling. A
    single-segment root (`config`) additionally demands an explicit path context, because the
    bare word is also an ordinary identifier -- see _SINGLE_SEGMENT_CONTEXT.

  * ROLE REFERENCES (roles_naming) -- a test that names a file by its path role (role("x"), role_rel("x")) holds neither
    its path nor its basename, so the call itself is the edge (rec-7152); reported with the precise data-edge hits.

  * RUN-BY-PATH EDGES (run_by_path_hits) -- a test that starts a script by its path, or loads a hook by its module name, holds
    that path or name and no import (rec-7609).

  * FILES THAT STILL NAME A DELETED MODULE (files_naming_deleted) -- a source file whose string holds a deleted module's name
    counts as changed, so its direct tests run (rec-7994).

All but the last two feed the protected (never-capped) set: Decision 135 permits capping only the
transitive import-closure residue, and none of these is transitive residue.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path, PurePosixPath

from scripts.checks._source_roots import SourceRoot, prefixes
from scripts.paths import CONTRACTS_REL, current, role, role_table

# Curated roots whose contents are GLOB-SCANNED by a validator, so that adding OR removing one
# file changes what an existing directory-counting test observes. Evidence (ci-failure recon,
# 60-day window): .github/workflows -- the test_real_workflows_dir cluster, 7 recs on one added
# workflow file; docs/contracts and config -- both measured at ZERO selected tests for a synthetic
# addition while carrying glob-scanning validators. `config` is the only SINGLE-SEGMENT entry and
# is kept on a re-measured, narrower basis: the structural size-governance class engine globs
# `config/*.yaml`, so a config/-root addition genuinely lands in its three test modules -- but
# only _SINGLE_SEGMENT_CONTEXT makes that signal separable from the 62 modules that merely use
# the WORD config. docs/plans is deliberately EXCLUDED: plan YAMLs are added on nearly every PR
# and validate_plan_documents is already pre_globs-gated on them, so the channel would cost ~15
# test modules per plan PR for no measured recall.
GLOB_SCANNED_DIRS: tuple[str, ...] = (".github/workflows", CONTRACTS_REL, "config")

# Statuses that change a directory's MEMBERSHIP, which is what a glob-scanning validator counts:
# an addition (tracked or untracked) and a deletion. "M" is deliberately absent -- an in-place
# edit leaves membership untouched and is already carried by the precise path/basename channels.
_MEMBERSHIP_CHANGING = ("A", "??", "D")

# A path separator as written in Python source: either a literal "/" inside one string, or the
# pathlib segment-join idiom `"a" / "b"` -- the real escaping test writes ROOT / ".github" /
# "workflows", so a plain-literal scan misses exactly the case this channel exists for.
_PATH_SEP = r"(?:/|['\"]\s*/\s*['\"])"

# A directory reference ENDS where a file reference would continue. Both halves are LOOKAHEADS so
# they compose on the same position: the first accepts the delimiters a directory literal may end
# on (a quote, a closing bracket, whitespace, a `/*` glob, a trailing-slash `"config/"`), and the
# second rejects a segment-join CONTINUATION. Without that second half a closing quote terminates
# the match, so `"docs" / "contracts" / "check-manifest.yaml"` and `"docs/contracts" / "x.yaml"`
# -- both readers of ONE file -- would drag in the whole directory.
_DIR_TERMINATOR = r"(?=['\"\)\s,\]:]|/\*|/['\"]|$)(?!['\"]\s*/)"

# The mirror guard on the LEADING side: the match must be the FIRST segment of its path
# expression, so `ROOT / "x" / "docs" / "contracts"` is the nested sibling x/docs/contracts and
# `root / "docs" / "config"` is docs/config -- exactly what the plain-literal form's path-boundary
# lookbehind already rejects. Python's re admits no variable-width lookbehind, so _PATH_SEP's
# `['\"]\s*/\s*['\"]` is spelled out as the four fixed-width forms its `\s*` can produce under
# ruff format (zero or one space either side of the `/`).
_NOT_A_LATER_SEGMENT = r"(?<!['\"]/['\"])(?<!['\"]\s/['\"])(?<!['\"]/\s['\"])(?<!['\"]\s/\s['\"])"

# A SINGLE-SEGMENT root (`config`) collides with the ordinary identifier and the ordinary English
# word of the same name, so it demands an explicit path context: `config/` continuing into a glob
# or closing the literal. Measured, the bare form put 67 test modules -- `_git(["config", ...])`
# subcommand strings, `tmp_path / "config"` fixture trees, prose -- into the never-capped
# PROTECTED set for one added config/ file, against 5 with this context requirement. The pathlib
# spelling `X / "config"` is deliberately NOT accepted here: it is byte-identical to the
# `tmp_path / "config"` fixture idiom (16 of the 67), and every measured genuine scanner of the
# config/ root -- the structural size-governance class engine's three test modules -- spells it
# `config/*.yaml`. Multi-segment roots are unambiguous and keep the full _DIR_TERMINATOR grammar.
_SINGLE_SEGMENT_CONTEXT = r"(?=/(?:\*|['\"]))"


def is_extra_tree_py(path: str, roots: tuple[str, ...], source: tuple[SourceRoot, ...]) -> bool:
    """A .py file outside the declared source and test roots -- no graph node, no mirror-map entry, no
    conftest channel; its only edge to a test is textual."""
    return path.endswith(".py") and not path.startswith(prefixes(source) + tuple(root + "/" for root in roots))


def _in_roots(path: str, roots: tuple[str, ...]) -> bool:
    return path.startswith(tuple(root + "/" for root in roots))


def run_by_path_hits(
    repo_root: Path, roots: tuple[str, ...], entries: Iterable[tuple[str, str]], source: tuple[SourceRoot, ...]
) -> set[str]:
    """Test modules that start or load a changed .py file without an import the graph can see.

    A source file counts when a test holds its path, or its quoted basename beside its folder's name (a path built from
    parts, for a subprocess or spec_from_file_location). An extra-tree file (a hook) also counts by its bare module name,
    imported after a sys.path insert or quoted.
    """
    patterns: list[tuple[str, str, re.Pattern[str]]] = []
    for status, path in entries:
        if status == "D" or not path.endswith(".py") or path.endswith("/__init__.py"):
            continue
        name = PurePosixPath(path)
        folder, stem = re.escape(name.parent.name), re.escape(name.stem)
        if path.startswith(prefixes(source)):
            by_parts = rf"(?=[\s\S]*['\"/]{folder}['\"/])[\s\S]*['\"/]{re.escape(name.name)}['\"]"
            patterns.append((name.name, path, re.compile(rf"\A{by_parts}")))
        elif is_extra_tree_py(path, roots, source):
            listed = r"(?:import|from[ \t]+[\w.]+[ \t]+import)[ \t]+(?:\w+(?:[ \t]+as[ \t]+\w+)?[ \t]*,[ \t]*)*"
            by_name = rf"(?:^|;)[ \t]*(?:{listed}|from[ \t]+){stem}\b|(['\"]){stem}\1"
            patterns.append((name.stem, path, re.compile(by_name, re.MULTILINE)))
    if not patterns:
        return set()
    return {
        rel_test
        for rel_test, text in scan_test_texts(repo_root, roots)
        if any(needle in text and (path in text or pattern.search(text)) for needle, path, pattern in patterns)
    }


def _strings_in(text: str) -> Iterator[str]:
    """The string constants of a Python source, docstrings left out; nothing when it does not parse."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose:
            yield node.value


def files_naming_deleted(
    repo_root: Path, entries: Iterable[tuple[str, str]], roots: tuple[str, ...], source: tuple[SourceRoot, ...]
) -> list[str]:
    """Source files that hold the name of a module this diff deletes as a whole word of a string.

    Such a file points at the deleted module as data (a rule id, a registry key), which no import shows. Only a name with an
    inner underscore counts: a one-word name (report, plan) is an ordinary word of many strings. A name that a module or
    package under a source root still has is left out: the module moved, or became a package.
    """
    gone = {
        PurePosixPath(path).stem
        for status, path in entries
        if status == "D" and path.endswith(".py") and path.startswith(prefixes(source)) and not _in_roots(path, roots)
    }
    gone = {name for name in gone if "_" in name.strip("_")}
    if not gone:
        return []
    files = sorted(
        {
            path
            for root in source
            for path in (repo_root / root.directory).rglob("*.py")
            if "__pycache__" not in path.parts and not _in_roots(path.relative_to(repo_root).as_posix(), roots)
        }
    )
    gone -= {path.parent.name if path.name == "__init__.py" else path.stem for path in files}
    if not gone:
        return []
    word = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, sorted(gone))) + r")(?!\w)")
    hits: list[str] = []
    for path in files:
        # Every file is parsed: an escape or a split literal hides the name from a search of the raw text.
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if any(word.search(value) for value in _strings_in(text)):
            hits.append(path.relative_to(repo_root).as_posix())
    return hits


def mention_pattern(basename: str) -> re.Pattern[str]:
    """Word-boundary basename occurrence anywhere in a text.

    A path prefix is allowed to precede it (so a docstring naming the full relative path of a
    same-named file in another directory still matches), but a word character, '-' or '.' may
    not: 'registry.yaml' must not match inside 'source_registry.yaml'. A trailing '.' IS
    allowed, because prose ends sentences with one.
    """
    return re.compile(r"(?<![\w.\-])" + re.escape(basename) + r"(?![\w\-])")


def directory_reference_pattern(dir_path: str) -> re.Pattern[str]:
    """Match `dir_path` written as a DIRECTORY, in either the plain-literal ("docs/contracts") or
    the pathlib segment-join ("docs" / "contracts") form.

    Never matches a SPECIFIC FILE inside it ("docs/contracts/check-manifest.yaml", or its
    segment-join spelling), never a nested sibling ("config/agentic", `ROOT / "x" / "docs" /
    "contracts"`), and -- for a single-segment root -- never the ordinary identifier of the same
    name (`config = {}`, `_git(["config", "user.email"])`, prose).
    """
    segments = [re.escape(p) for p in dir_path.split("/")]
    if len(segments) == 1:
        return re.compile(_NOT_A_LATER_SEGMENT + r"(?<![\w./\-])" + segments[0] + _SINGLE_SEGMENT_CONTEXT)
    return re.compile(_NOT_A_LATER_SEGMENT + r"(?<![\w./\-])" + _PATH_SEP.join(segments) + _DIR_TERMINATOR)


def distribution_dirs(repo_root: Path, source: tuple[SourceRoot, ...]) -> tuple[str, ...]:
    """The folders below the project root that build a declared source root: its nearest ancestor with a pyproject.toml."""
    found: list[str] = []
    for root in source:
        for parent in PurePosixPath(root.directory).parents:
            if parent.as_posix() != "." and (repo_root / parent / "pyproject.toml").is_file():
                found.append(parent.as_posix())
                break
    return tuple(found)


def new_file_reference_dirs(entries: Iterable[tuple[str, str]], built: tuple[str, ...] = ()) -> list[str]:
    """Directories to scan for directory-reference edges: the parent of every non-.py file whose
    diff status CHANGES that directory's membership -- an addition (A/untracked) or a deletion
    (D) -- and that sits at or below a curated glob-scanned root. (The name is the channel's
    founding case; a retirement opens the identical edge, see the module docstring.)

    The parent, not the root, so `config/agent/data_quality/x.yaml` matches the tests that scan
    that leaf directory rather than every test that mentions `config`.

    `built` is distribution_dirs()'s answer: the folders that build a declared source root. Any change below one
    adds that folder, whatever the change's status or suffix.
    """
    dirs: set[str] = set()
    for status, path in entries:
        dirs.update(d for d in built if path.startswith(d + "/"))
        if status not in _MEMBERSHIP_CHANGING or path.endswith(".py"):
            continue
        parent = PurePosixPath(path).parent.as_posix()
        if any(parent == root or parent.startswith(root + "/") for root in GLOB_SCANNED_DIRS):
            dirs.add(parent)
    return sorted(dirs)


# A test that names a file by its path role: role("x"), paths.role_rel("x"), _role_rel("x"). Literal names only: other quoted
# role names in the same module are mostly ordinary words ("decisions", "capture"). Only role, role_rel, _role and _role_rel
# are matched: no test imports them under another name.
_ROLE_CALL_RE = re.compile(r"\b_?role(?:_rel)?\(\s*['\"](\w+)['\"]")


def roles_naming(paths: Iterable[str]) -> frozenset[str]:
    """The path roles whose file is one of `paths` (project-relative).

    A folder role is left out: like a folder literal it names no file, and nearly every pull request changes a plan or a
    verification record.
    """
    changed = set(paths)
    active = current()
    named: set[str] = set()
    for name, row in role_table(active).items():
        target = role(name, active)
        if row.path.endswith("/") or not target.is_relative_to(active.project_root):
            continue
        if target.relative_to(active.project_root).as_posix() in changed:
            named.add(name)
    return frozenset(named)


TEST_MODULE_GLOB = "test_*.py"


def scan_test_texts(repo_root: Path, roots: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    """Yield (repo-relative posix path, text) for every readable <declared root>/**/test_*.py, in sorted order.

    Test modules only (pyproject python_files): a non-test module such as tests/persona_hosts/conformance_suite.py has its
    own dedicated CI step and must not be selected into the fast tier by a text channel.

    One shared read for every text channel -- reading the 653-file, 7 MB tests tree once costs
    ~0.15 s, and doing it per-channel would multiply that against the fast tier's budget.
    """
    for root in roots:
        tests_dir = repo_root / root
        if not tests_dir.is_dir():
            continue
        for path in sorted(tests_dir.rglob(TEST_MODULE_GLOB)):
            if "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            yield path.relative_to(repo_root).as_posix(), text


_QUOTED_SEGMENT_RE = re.compile(r"(?<=['\"/])[^'\"/]+(?=['\"])")
_MENTION_TOKEN_RE = re.compile(r"[\w.\-]+")


def _mention_tokens(text: str) -> set[str]:
    """The strings mention_pattern can match in `text` for a basename made only of [\\w.\\-] characters.

    mention_pattern needs no [\\w.\\-] character before the basename, so a match starts at the start of a maximal
    [\\w.\\-] run; it allows only '.' or a non-word character after it, so it ends at the end of the run or just
    before a '.' inside it. Each run and each prefix of it that ends before a '.' is such a string.
    """
    tokens: set[str] = set()
    for run in _MENTION_TOKEN_RE.findall(text):
        tokens.add(run)
        start = run.find(".", 1)
        while start != -1:
            tokens.add(run[:start])
            start = run.find(".", start + 1)
    return tokens


def scan_reference_channels(
    repo_root: Path,
    roots: tuple[str, ...],
    *,
    path_literals: Sequence[str],
    quoted_patterns: Sequence[re.Pattern[str]],
    mention_basenames: Sequence[str],
    directory_paths: Sequence[str],
    quoted_needles: Sequence[str] | None = None,
    segment_patterns: Sequence[tuple[str, re.Pattern[str]]] = (),
    role_names: frozenset[str] = frozenset(),
) -> tuple[set[str], set[str], set[str]]:
    """One pass over tests/**/test_*.py: returns (precise, mention, directory_reference) hit sets.

    `precise` and `mention` are disjoint -- a file that matches precisely is attributed there and
    is not re-reported as a weaker mention hit. `directory_reference` is independent and may
    overlap either (the caller resolves provenance precedence).

    A folder move puts thousands of candidates here, so each channel looks its candidates up exactly instead of
    scanning every text once per candidate (selection is unchanged; every lookup is a necessary condition of the
    regex or literal it gates, and the regex still decides):
    - path literals are grouped by parent prefix (text up to the last "/"); a group is checked only when its prefix
      is in the text.
    - `segment_patterns` holds (basename, pattern) pairs whose every match has the basename as a WHOLE quoted segment
      (a quote or "/" on its left, a quote on its right; the basename holds neither character). A pattern runs only
      when its basename is among the text's quoted segments. A pattern that also matches unquoted text (a dotted
      module name) or a basename holding a quote or "/" must not be passed here; use `quoted_patterns`.
    - `quoted_patterns` with `quoted_needles` (one literal every match must contain) keep the `in` pre-filter.
    - a mention basename made only of word, "." and "-" characters is matched by token membership (see
      _mention_tokens); mention_pattern is built only for the other basenames.
    - `role_names` are the path roles of the changed files (roles_naming); a call that names one is a precise hit.
    """
    if quoted_needles is None:
        quoted_pairs = [("", p) for p in quoted_patterns]
    else:
        quoted_pairs = list(zip(quoted_needles, quoted_patterns, strict=True))
    literal_groups: dict[str, list[str]] = {}
    for literal in path_literals:
        literal_groups.setdefault(literal[: literal.rfind("/") + 1], []).append(literal)
    segment_groups: dict[str, list[re.Pattern[str]]] = {}
    for basename, pattern in segment_patterns:
        segment_groups.setdefault(basename, []).append(pattern)
    token_names = {name for name in mention_basenames if _MENTION_TOKEN_RE.fullmatch(name)}
    regex_names = [name for name in mention_basenames if name not in token_names]
    mention_patterns = {name: mention_pattern(name) for name in regex_names}
    # Every directory form the regex accepts still ends in the literal last path component, so
    # that component's presence is a necessary condition -- the same C-level pre-filter the
    # mention channel uses, applied to a pattern whose alternation makes it the costlier of the two.
    dir_patterns = [(d.rsplit("/", 1)[-1], directory_reference_pattern(d)) for d in directory_paths]
    precise: set[str] = set()
    mention: set[str] = set()
    directory: set[str] = set()
    for rel_test, text in scan_test_texts(repo_root, roots):
        if (
            any(prefix in text and any(literal in text for literal in group) for prefix, group in literal_groups.items())
            or (segment_groups and _segment_hit(text, segment_groups))
            or any(n in text and p.search(text) for n, p in quoted_pairs)
            or (role_names and not role_names.isdisjoint(_ROLE_CALL_RE.findall(text)))
        ):
            precise.add(rel_test)
        elif (token_names and not token_names.isdisjoint(_mention_tokens(text))) or any(
            name in text and mention_patterns[name].search(text) for name in regex_names
        ):
            mention.add(rel_test)
        if any(leaf in text and pattern.search(text) for leaf, pattern in dir_patterns):
            directory.add(rel_test)
    return precise, mention, directory


def _segment_hit(text: str, segment_groups: dict[str, list[re.Pattern[str]]]) -> bool:
    """True when a pattern in a group whose basename is a quoted segment of `text` matches it."""
    found = segment_groups.keys() & set(_QUOTED_SEGMENT_RE.findall(text))
    return any(pattern.search(text) for basename in found for pattern in segment_groups[basename])
