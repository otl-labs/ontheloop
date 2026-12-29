"""Verifier-weakening control for check-fleet tier membership (Decision 187, LSA-01 leg a).

Protects a manifest Entry's tier membership -- `pre`, `full_segment`, `pre_globs` -- against a
silent demotion: losing `pre`, losing `full_segment`, or narrowing `pre_globs` below its prior
coverage. The protected set is DERIVED from the git base ref every run, never a committed roster:
the manifest path set is the union of head-disk (`scripts/checks/*/_manifest.py`) and base
(`git ls-tree` against origin/main), so a check added tomorrow is protected the moment it merges
and a whole domain manifest deleted mid-diff cannot hide its entries. Base text for all domains
arrives through ONE batched `git cat-file --batch` closure, so the subprocess count this check
pays is independent of the domain count.

Binds to the shared marker-authorization mechanism (scripts/checks/_marker_guard.py, Decision
165 point 1's consolidation) via its check_state_diff/check_present_markers sibling pair, never a
copy of it. `TierState` carries the strength relation; `weakened`/`gates_deletion` are this gate's
own implementations of the two generic hooks RegistrySpec declares. Authorization is CHECK-NAME
level: every key this gate hands to the shared mechanism is a bare check name (no "/"), so
`_expand_ancestor_candidates` yields only the name itself -- a Decision naming `scripts/checks`
generically can never authorize a specific check's demotion.

Every git probe this module makes is FAIL-LOUD, never fail-open: a non-zero `git cat-file --batch`
(no base blob was read) or `git ls-files` (the coverage-superset leg is unmeasurable) SKIPs via
registry.skipped rather than degrading to an empty base or an empty head file list -- either of
which would print an affirmative PASS over an oracle that never ran (Decision 55).

Deletion has no marker escape by construction: a removed entry has no head line to carry one, and
check_state_diff's deletion branch never consults any marker text. Retirement is mark-then-drop
across two PRs (demote-with-marker, merge, then delete the now-unsequenced entry for free).

A `pre_globs` value is read through scripts/checks/_manifest_globs.py: string literals plus starred names of
single-binding all-string tuples in scripts/checks/_schema.py (splats), resolved against each side's own
_schema blob so a narrowed shared tuple narrows every Entry that splats it. A role: pattern resolves the same way,
through each side's own path role tables, so repointing a role narrows every Entry that names it, unless the old path's
files are gone at head; a role that left the table is unresolvable. An unresolvable head view, any other
tier-field form the helper rejects or code beside the ENTRIES tuple fails in a head pass with no marker escape; an
unresolvable base view reads as narrowed (fail-closed).

Runs UNGATED in --pre (pre_globs=None) by design: the fixed-point raise in
scripts/checks/registry.py refuses a glob-gated Entry for this check specifically, because a gated
gate is one narrow-the-globs edit away from not running on the diff that demotes it.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Callable, cast

from scripts.checks import _common, _manifest_globs, _marker_guard, registry
from scripts.decisions.ids import DEC_ID_TEXT
from scripts.paths.at_ref import rel_or, tree_reader, tree_rel
from scripts.paths.roles import FORMER_TABLE, ROLES_REL, project_roles_rel
from scripts.paths.roots import files

# The marker token this gate binds to (docs/contracts/marker-grammar.yaml). A plain module-level
# string constant, never a check-name roster -- and the ONE thing scanned for at derivation time
# by tests/checks/registry/test_sequences.py::TestWeakeningGateFixedPoint's carrier-constant pin
# (which module owns a constant equal to this token's value), so registry._WEAKENING_GATE's value
# is proven by derivation rather than compared to a literal.
TOKEN = "tier-demotion-approved"

_SCHEMA_REL = "scripts/checks/_schema.py"
_MANIFEST_GLOB = "*/_manifest.py"
_MANIFEST_PATH_RE = re.compile(r"^scripts/checks/[^/]+/_manifest\.py$")
_MARKER_RE = re.compile(rf"#\s*{re.escape(TOKEN)}:\s*({DEC_ID_TEXT})\s*(.*)$")


GlobSet = tuple[str, ...] | None
RelOf = Callable[[str], str]


@dataclass(frozen=True)
class TierState:
    """The strength relation this gate's `weakened`/`gates_deletion` hooks compare: `pre` and
    `full_segment` are DIRECTION-GATED transitions (a legitimate weaker state exists -- 12 live
    entries are deliberately full-only), and `pre_globs` is a coverage set rather than a scalar."""

    pre: bool
    full_segment: str | None
    pre_globs: _manifest_globs.View


def _bool_literal(node: ast.expr | None, *, default: bool) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return node.value
    return default


def _str_or_none_literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, str)):
        return node.value
    return None


def _marker_on_span(lines: list[str], start: int, end: int) -> tuple[str | None, str | None]:
    """Scan an AST call's own line span [start, end] (1-indexed, inclusive) for a `# {TOKEN}:
    dec-NNN <reason>` marker -- the entry-line-span placement rule (mirrors
    validate_root_scoped_diff_base.py's `_call_has_waiver` lineno..end_lineno idiom). A marker
    with no reason text parses as no marker at all (this token's declared reason_required: true),
    matching _marker_guard's own require_reason semantics without importing its private helper."""
    for lineno in range(start, end + 1):
        if not (1 <= lineno <= len(lines)):
            continue
        match = _MARKER_RE.search(lines[lineno - 1])
        if not match:
            continue
        reason = match.group(2).strip()
        if not reason:
            continue
        return match.group(1), reason
    return None, None


def _is_entry_call(func: ast.expr) -> bool:
    """Entry-call acceptance, MIRRORING scripts/checks/deps/validate_check_manifests.py's
    `_entry_calls`: a bare `Entry(...)` or any attribute form (`_schema.Entry(...)`). Detection
    narrower than the manifest GRAMMAR validator's would leave an Entry spelled the other legal
    way invisible to this gate at BOTH base and head -- that is, permanently demotable."""
    if isinstance(func, ast.Name):
        return func.id == "Entry"
    return isinstance(func, ast.Attribute) and func.attr == "Entry"


def extract_tier_states(text: str) -> dict[str, _marker_guard.StateEntry]:
    """spec.state_extractor: one StateEntry per `Entry(...)` call found anywhere in `text` (a
    domain _manifest.py's content), keyed by its own name literal -- read from `name=`, or failing
    that from the first positional argument (Entry's own first field), so neither spelling the
    grammar validator accepts escapes this gate. Never raises on malformed input -- an unparseable
    file (SyntaxError, or ValueError on embedded null bytes), or an Entry call whose name is not a
    bare string literal, contributes no entries rather than crashing the gate."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return {}
    bindings = _manifest_globs.schema_bindings(tree)
    lines = text.splitlines()
    entries: dict[str, _marker_guard.StateEntry] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_entry_call(node.func)):
            continue
        kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        name_node = kwargs["name"] if "name" in kwargs else (node.args[0] if node.args else None)
        name = _str_or_none_literal(name_node)
        if not name:
            continue
        state = TierState(
            pre=_bool_literal(kwargs.get("pre"), default=False),
            full_segment=_str_or_none_literal(kwargs.get("full_segment")),
            pre_globs=_manifest_globs.pre_globs_view(kwargs.get("pre_globs"), bindings),
        )
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        marker, reason = _marker_on_span(lines, node.lineno, end)
        entries[name] = _marker_guard.StateEntry(state=state, marker=marker, reason=reason)
    return entries


def _marker_entries_view(text: str) -> dict[str, _marker_guard.MarkerEntry]:
    """spec.extractor -- the check_present_markers-facing projection of extract_tier_states, so
    the retroactive scan (which reads spec.extractor, never spec.state_extractor) sees the same
    marker/reason pairs. `value` is a dummy float: check_present_markers never reads it."""
    return {
        key: _marker_guard.MarkerEntry(0.0, entry.marker, entry.reason) for key, entry in extract_tier_states(text).items()
    }


def _globs_narrowed(base_globs: tuple[str, ...] | None, head_globs: tuple[str, ...] | None, head_files: list[str]) -> bool:
    """MEASURED fnmatch coverage superset over `head_files` (one `git ls-files` at HEAD, never
    the base file list -- the reading that lets a glob re-pointed across a same-PR rename pass
    unmarked: the base glob's matched set, evaluated against files that exist at HEAD, is empty
    once the old directory is gone, and the empty set is trivially a subset of anything). `None`
    is maximal coverage (ungated matches everything): losing it (some tuple replacing `None`) is
    always a narrowing; gaining it (`None` replacing some tuple) is never one.

    The identical-globs short circuit is not a micro-optimisation: unchanged entries are the COMMON
    path on every diff, and without it each one pays two full fnmatch sweeps of the whole
    `git ls-files` list. Measured on the live tree, 124 of 125 entries take this branch and the
    check costs 0.089s instead of 0.884s with identical verdicts. The check runs UNGATED in --pre
    by design, so that cost is paid on every diff and was already within 7% of Decision 187's own
    reversal condition c4 ("common-path cost exceeds 1s")."""
    if base_globs == head_globs:
        return False
    if head_globs is None:
        return False
    if base_globs is None:
        return True
    base_matched = {f for f in head_files if any(fnmatch(f, g) for g in base_globs)}
    head_matched = {f for f in head_files if any(fnmatch(f, g) for g in head_globs)}
    return not (base_matched <= head_matched)


def _make_weakened(
    head_files: list[str],
    base_tuples: dict[str, tuple[str, ...]] | None = None,
    head_tuples: dict[str, tuple[str, ...]] | None = None,
    base_glob: Callable[[str], str] = _manifest_globs.no_roles,
    head_glob: Callable[[str], str] = _manifest_globs.no_roles,
) -> Callable[[object, object], bool]:
    def weakened(base: object, head: object) -> bool:
        if not (isinstance(base, TierState) and isinstance(head, TierState)):
            raise TypeError(f"weakened() expects TierState, got {type(base)!r}/{type(head)!r}")
        if base.pre and not head.pre:
            return True
        if base.full_segment is not None and head.full_segment is None:
            return True
        base_globs = _manifest_globs.resolve(base.pre_globs, base_tuples or {}, base_glob)
        head_globs = _manifest_globs.resolve(head.pre_globs, head_tuples or {}, head_glob)
        base_bad, head_bad = (isinstance(g, _manifest_globs.Unresolvable) for g in (base_globs, head_globs))
        resolved = (cast(GlobSet, base_globs), cast(GlobSet, head_globs), head_files)
        return (base_bad and not head_bad) if (base_bad or head_bad) else _globs_narrowed(*resolved)

    return weakened


def _role_tables() -> list[str]:
    instance_rel = PurePosixPath(files().project_file).parent.as_posix()
    return [ROLES_REL, project_roles_rel(instance_rel), FORMER_TABLE]


def _role_readings(root: Path, read_base: Callable[[str], str]) -> tuple[RelOf, RelOf]:
    """How each side turns a role into a path, base then head; read_base must cover _role_tables()."""
    instance_rel = PurePosixPath(files().project_file).parent.as_posix()
    base = tree_rel(lambda rel: read_base(rel) or None, instance_rel, "base")
    return base, tree_rel(tree_reader(root), instance_rel, "head")


def _repointed_roles(texts: list[str], base_rel: RelOf, head_rel: RelOf) -> list[str]:
    """One line per role named in a manifest that has another path at head: what an Entry nobody edited was narrowed by."""

    held = {
        node.value
        for text in texts
        for node in ast.walk(_manifest_globs.parse_module(text))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    names = sorted({name for glob in held if (name := registry.role_name(glob))})
    pairs = ((name, rel_or(base_rel, name, "no path"), rel_or(head_rel, name, "no path")) for name in names)
    return [f"role {name}: {old} at the base, {new} now" for name, old, new in pairs if old != new]


def _head_tier_field_violations(rel_path: str, text: str, tuples: dict[str, tuple[str, ...]], rel_of: RelOf) -> list[str]:
    tree = _manifest_globs.parse_module(text)
    bindings = _manifest_globs.schema_bindings(tree)
    found = [
        f"{rel_path}: {message} -- no marker escape (state invariant)."
        for message in _manifest_globs.manifest_shape_violations(tree)
    ]
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_entry_call(node.func)):
            continue
        name = next((kw.value.value for kw in node.keywords if kw.arg == "name" and isinstance(kw.value, ast.Constant)), None)
        for message in _manifest_globs.tier_field_violations(node, bindings, tuples, registry.expander(rel_of)):
            found.append(f"{rel_path}: Entry {name!r}: {message} -- no marker escape (state invariant).")
    return found


def gates_deletion(base: object) -> bool:
    """True iff `base` was sequenced at all (pre OR full_segment) -- a deletion at head then has
    no marker able to rescue it. An already-unsequenced entry (both False) deletes for free."""
    if not isinstance(base, TierState):
        raise TypeError(f"gates_deletion() expects TierState, got {type(base)!r}")
    return base.pre or base.full_segment is not None


def _head_manifest_paths(root: Path) -> list[str]:
    checks_dir = root / "scripts" / "checks"
    if not checks_dir.exists():
        return []
    return sorted(p.relative_to(root).as_posix() for p in checks_dir.glob(_MANIFEST_GLOB))


def _base_manifest_paths(root: Path) -> list[str]:
    result = _common.run(
        ["git", "ls-tree", "-r", "--name-only", "origin/main"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=root,
    )
    if result.returncode != 0:
        return []
    return sorted({line.strip() for line in result.stdout.splitlines() if _MANIFEST_PATH_RE.fullmatch(line.strip())})


def _batched_base_reader(root: Path, rel_paths: list[str]) -> Callable[[str], str] | None:
    """ONE `git cat-file --batch` call fetching every `rel_paths` entry's origin/main blob (or ""
    when the path does not exist at that ref -- a brand-new manifest domain, not an unreachable
    base) -- so the subprocess count check_state_diff pays does not fan out with the domain count.
    Byte-precise slicing (bytes in, bytes out, decoded per-blob) so a multi-byte UTF-8 character
    straddling a chunk boundary is never mis-sliced.

    Returns None -- never a reader -- when that subprocess ITSELF fails (non-zero return code).
    git's stdout is empty then, which is byte-for-byte indistinguishable from "every path is absent
    at the base ref": mapping it to "" would make every head entry read as brand-new (free) and
    every deletion invisible, and the gate would print an affirmative PASS having read no base at
    all -- Decision 55's missing-oracle-looks-like-a-passing-oracle shape exactly. The caller turns
    this None into a loud SKIP. A path genuinely absent at a REACHABLE base ref is NOT this case:
    git reports it as a `missing` line with a zero return code, and still reads as ""."""
    if not rel_paths:
        return lambda _rel_path: ""
    stdin_payload = "".join(f"origin/main:{p}\n" for p in rel_paths).encode("utf-8")
    result = _common.run(["git", "cat-file", "--batch"], input=stdin_payload, capture_output=True, cwd=root)
    if result.returncode != 0:
        return None
    output = result.stdout if isinstance(result.stdout, bytes) else b""
    contents: dict[str, str] = {}
    pos = 0
    for rel_path in rel_paths:
        newline = output.find(b"\n", pos)
        if newline == -1:
            contents[rel_path] = ""
            continue
        header = output[pos:newline].decode("utf-8", errors="replace")
        pos = newline + 1
        parts = header.split()
        if len(parts) == 3 and parts[1] == "blob":
            size = int(parts[2])
            contents[rel_path] = output[pos : pos + size].decode("utf-8", errors="replace")
            pos += size + 1
        else:
            contents[rel_path] = ""
    return lambda rel_path: contents.get(rel_path, "")


@registry.register("validate_tier_demotion_markers", owner="platform")
def validate_tier_demotion_markers(failed: list[str], root: Path | None = None) -> None:
    """Fail on an unauthorized check-fleet tier demotion (pre lost, full_segment lost, pre_globs
    coverage narrowed) or the removal of a still-sequenced manifest Entry. See module docstring.
    """
    print("\n=== Check-fleet tier-demotion gate (Decision 187, LSA-01 leg a) ===")
    target_root = root if root is not None else _common.ROOT

    if not _common.origin_main_reachable(target_root):
        print("  SKIP: origin/main unreachable (advisory locally, authoritative in CI).")
        registry.skipped("origin/main unreachable")
        return

    all_paths = sorted(set(_head_manifest_paths(target_root)) | set(_base_manifest_paths(target_root)))
    base_reader = _batched_base_reader(target_root, [*all_paths, _SCHEMA_REL, *_role_tables()])
    if base_reader is None:
        print("  SKIP: `git cat-file --batch` failed -- no base blob was read (advisory locally, authoritative in CI).")
        registry.skipped("git cat-file --batch failed")
        return

    ls_files = _common.run(
        ["git", "ls-files"], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=target_root
    )
    if ls_files.returncode != 0:
        print("  SKIP: `git ls-files` failed -- the pre_globs coverage-superset leg is unmeasurable.")
        registry.skipped("git ls-files failed")
        return
    head_schema = target_root / _SCHEMA_REL
    head_tuples = _manifest_globs.schema_glob_tuples(
        head_schema.read_text(encoding="utf-8", errors="replace") if head_schema.exists() else ""
    )
    base_rel, head_rel = _role_readings(target_root, base_reader)
    base_tuples = _manifest_globs.schema_glob_tuples(base_reader(_SCHEMA_REL))
    readings = (registry.expander(base_rel), registry.expander(head_rel))
    weakened = _make_weakened(ls_files.stdout.splitlines(), base_tuples, head_tuples, *readings)

    violations: list[str] = []
    union_of_keys: set[str] = set()

    for rel_path in all_paths:
        current_path = target_root / rel_path
        current_text = current_path.read_text(encoding="utf-8", errors="replace") if current_path.exists() else ""
        base_text = base_reader(rel_path)
        union_of_keys |= set(extract_tier_states(current_text)) | set(extract_tier_states(base_text))
        if current_path.exists():
            violations.extend(_head_tier_field_violations(rel_path, current_text, head_tuples, head_rel))

        spec = _marker_guard.RegistrySpec(
            rel_path=rel_path,
            token=TOKEN,
            gated_direction="down",
            extractor=_marker_entries_view,
            gates_new_entry=lambda _value: False,
            label="Check-fleet tier-demotion gate (Decision 187)",
            reason_required=True,
            state_extractor=extract_tier_states,
            weakened=weakened,
            gates_deletion=gates_deletion,
        )
        violations.extend(_marker_guard.check_state_diff(spec, base_reader=base_reader))
        violations.extend(_marker_guard.check_present_markers(spec))

    if violations:
        print("Tier-demotion violations:")
        texts = [base_reader(rel) for rel in (*all_paths, _SCHEMA_REL)]
        for v in [*violations, *_repointed_roles(texts, base_rel, head_rel)]:
            print(f"  - {v}")
        failed.append("Check-fleet tier-demotion gate")
    else:
        print(f"  PASS: {len(union_of_keys)} manifest entries clean across {len(all_paths)} domain(s).")

    registry.examined(len(union_of_keys), unit="manifest_entries")
