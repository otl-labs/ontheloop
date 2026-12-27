"""Live, cacheless, strictly-additive affected-set derivation for the --pre fast tier.

Decision affected-set-selection (amends Decision 73's fast-tier selection mechanism, its 2nd
amendment). Upgrades the --pre gate from an edited-set (test files literally in the diff) to a
live per-run affected-set (tests AFFECTED by the diff), so a source-only PR -- or a test broken
by a change it does not itself contain -- is caught pre-merge.

Unions the channels named in CHANNEL_NAMES over the edited-set, STRICTLY ADDITIVELY (selection
can only grow, never shrink):
  1. import-closure reverse-deps (a BFS over scripts.dependency_graph.build_graph() reversed) --
     candidates are a changed non-test .py under a source root OR a non-test, non-conftest .py
     under tests/ (VTS-01: tests/fixtures/** shared helpers are graph nodes too, so their direct
     importers must be candidates, not silently invisible).
  2. data-edge PRECISE match (path or quoted-token reference, never a bare substring) over
     non-.py data artifacts changed in the diff PLUS the deleted-.py-bytes case (Incident B) --
     generalises and retires scripts/validate.py's old select_roadmap_guard_tests special case --
     PLUS (VTS-02) a structural identifier-boundary dotted-module-token match for D-status .py,
     so a deleted module's importer is selected even when no test text mentions its path/basename
     -- PLUS extra-tree .py candidates (a changed .py outside every source and test root)
     -- PLUS a test that calls role("x") or role_rel("x") for the path role of a changed file (affected_channels.roles_naming).
     The text channels scan test modules (tests/**/test_*.py) only (Decision 281 cl.2: edited-set floor unchanged).
  3. scripts.test_coverage_checker.map_source_to_test() mirror map (read-only use). A changed registered check also maps to
     its registry's mirror tests (affected_graph._registry_dispatching).
  4. conftest-subtree rule (a changed tests/**/conftest.py selects EVERY test_*.py under it,
     PROTECTED/uncapped) -- pytest imports a conftest for every test collected beneath it, a real
     structural dependency, not a heuristic, so this channel is unconditional (W2-D, amends
     VTS-03). The root tests/conftest.py and any autouse-declaring conftest still classify as
     FORCING (conftest_subtree_forced) for provenance, since every test's *behavior* can change
     there, not just its import graph; a plain sub-conftest now protects its subtree too
     (conftest_subtree_structural) instead of landing in the cappable residue pool.
     _is_forcing_conftest's autouse text-regex remains a valid escalation signal -- it is no
     longer the only path to protection.
  5. prose-mention and newly-added-file directory-reference edges -- see the roster and the
     escape evidence in scripts/checks/deps/affected_channels.py.

A ~35-module CAP protects against the import-closure channel's combinatorial blow-up. Every
channel in _PROTECTED_CHANNELS is NEVER deferred (the additive-only invariant); only the
TRANSITIVE residue (indirect import-closure ancestors) is subject to the cap -- W2-D removed the
conftest-subtree channel from the cappable pool entirely, since a conftest-subtree hit is now
protected regardless of forcing status. The residue holds its OWN cap-sized budget and is kept
nearest-first in whole import-distance layers (see _residue_keep_set), so protected growth can
never evict it and no layer's coverage is decided by filename. Overflow is deferred LOUDLY (never
silently dropped) -- the full tier still covers it.

On any internal exception, falls back to the edited-set and prints a loud warning (Decision 55:
fail loud, never silently shrink below the edited-set).

The emitted selection-manifest.json is an OUTPUT/observability artifact ONLY -- it is NEVER read
back as a selection input (no persisted selection cache, no coverage cache; this is what makes
the derivation "live" and "cacheless").

This module owns the derivation, the cap and the manifest. The channel implementations live in
two siblings: scripts/checks/deps/affected_graph.py (the graph/structural channels -- import
closure, the tests-tree direct-importer scan, the mirror map, and the candidate predicates that
admit paths into them) and scripts/checks/deps/affected_channels.py (the text/reference
channels).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from scripts.checks import _common
from scripts.checks._source_roots import SourceRoot, require_source_roots
from scripts.checks._testpaths import (
    PYPROJECT_REL,
    TestRootsError,
    collapse_roots,
    declared_test_roots,
    roots_from_pyproject_text,
)
from scripts.checks.deps.affected_channels import (
    distribution_dirs,
    is_extra_tree_py,
    new_file_reference_dirs,
    roles_naming,
    scan_reference_channels,
)
from scripts.checks.deps.affected_graph import (
    _import_closure_channel,
    _is_changed_source_py,
    _is_changed_tests_helper_py,
    _mirror_map_channel,
    _tests_tree_import_closure_channel,
    edited_test_re,
)
from scripts.dependency_graph import _file_to_module

CAP = 35

# How _residue_keep_set ranks the cappable residue, recorded in the manifest so a post-merge
# escape can be attributed to the ranking that produced it and not just to "the cap".
_RESIDUE_RANKING = "bfs_distance_layers_then_path"

# Defensive rank for a residue member with no measured import distance. Every residue member
# comes from the import closure, so a distance is always recorded; ranking an impossible member
# last beats a KeyError, which would drop the whole derivation to the edited-set fallback.
_UNRANKED_DISTANCE = 1 << 30

# Channels that are NEVER capped, in provenance-precedence order (a test hit by several channels
# is attributed to the first one here). Decision 135 permits deferring only the transitive
# import-closure residue; every other channel is either the edited set itself or a precise,
# bounded edge. mirror_map joins them because it is a curated exact source<->test mapping, plus the
# one registry that runs a manifest-named check (rec-6492), not a closure -- deferring it is what
# let `A <new source>.py` reach main with its own mirror test unrun.
# conftest_subtree_structural joins them (W2-D): pytest importing a conftest for every
# test beneath it is a structural dependency, not a heuristic, so capping it silently drops real
# coverage (tests/checks/conftest.py alone governs 176 test files). The cappable remainder is
# just ("import_closure_transitive",).
_PROTECTED_CHANNELS = (
    "edited_set",
    "import_closure_direct",
    "data_edge",
    "mirror_map",
    "data_edge_mention",
    "directory_reference",
    "conftest_subtree_forced",
    "conftest_subtree_structural",
)

CHANNEL_NAMES = _PROTECTED_CHANNELS + ("import_closure_transitive",)

# VTS-06: emit_manifest's write target when repo_root is None (production default). A
# module-level constant (rather than an inline expression in emit_manifest) so an autouse test
# fixture (tests/conftest.py's _isolate_selection_manifest, mirroring _isolate_plans_jsonl) can
# monkeypatch it to a per-test temp path -- otherwise every tests/validate/ orchestrator test
# that drives _validate.main() --pre would clobber the tracked logs/debug/selection-manifest.json
# with fixture data. Production behaviour is unchanged: this resolves to the identical path the
# inline expression previously computed.


DEBUG_MANIFEST_PATH: Path


def _lazy_attr(name: str) -> Path:
    if name == "DEBUG_MANIFEST_PATH":
        return _common.ROOT / "logs" / "debug" / "selection-manifest.json"
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if not TYPE_CHECKING:
    __getattr__ = _lazy_attr


_ADDED_OR_MODIFIED = ("A", "M", "??")


def _data_edge_reference_candidates(
    entries: list[tuple[str, str]], roots: tuple[str, ...], source: tuple[SourceRoot, ...]
) -> list[tuple[str, str]]:
    """(basename, relpath) candidates for the data-edge channel: any changed non-.py file
    (added/modified/untracked), any DELETED .py file (Incident B: a deleted test file's bytes are
    referenced, by basename, from a surviving meta-test), and any EXTRA-TREE .py file -- one
    outside the declared source and test roots (setup.py, .claude/hooks/*.py, .claude/statusline.py), which has
    no graph node and no mirror-map entry, so a text edge is its only edge to a test at all."""
    candidates: list[tuple[str, str]] = []
    for status, path in entries:
        if path.endswith(".py") and status != "D" and not is_extra_tree_py(path, roots, source):
            continue
        candidates.append((Path(path).name, path))
    return candidates


def _quoted_token_pattern(basename: str) -> re.Pattern[str]:
    """PRECISE quoted-token match: the basename must appear as a whole quoted string, optionally
    with a path prefix ending in '/', e.g. "ROADMAP-PLATFORM.yaml" or "docs/ROADMAP-PLATFORM.yaml".
    Deliberately NOT a bare substring match -- a common basename (config.py, utils.py,
    __init__.py) embedded inside a longer, unrelated identifier (e.g. "myconfig.py_backup")
    must not match."""
    return re.compile(r"['\"]([^'\"]*/)?" + re.escape(basename) + r"['\"]")


def _dotted_token_pattern(dotted: str) -> re.Pattern[str]:
    """VTS-02: identifier-boundary structural match for a dotted module name -- matches
    'scripts.foo' as a whole dotted token (e.g. inside `import scripts.foo` or a
    `patch("scripts.foo.run")` string) but never inside a longer name: neither a word character
    nor '.' may immediately precede or follow the match, so 'scripts.foo' does not match
    'scripts.foobar' (blocked by the trailing word-char lookahead) or 'scripts.foo.bar' (blocked
    by the trailing '.' lookahead)."""
    return re.compile(r"(?<![\w.])" + re.escape(dotted) + r"(?![\w.])")


def _deleted_py_dotted_needles(entries: list[tuple[str, str]], repo_root: Path) -> list[str]:
    """VTS-02: the dotted module name of each D-status .py path, computed purely from the path string via the SAME
    dotted-name convention as dependency_graph._file_to_module (repo-root-prefixed, trailing __init__ dropped) -- no
    filesystem access needed since a deleted file's dotted name is fully determined by its former path. Each match of
    its _dotted_token_pattern must contain this name, so it doubles as the pattern's literal pre-filter."""
    needles: list[str] = []
    for status, path in entries:
        if status != "D" or not path.endswith(".py"):
            continue
        dotted = _file_to_module(repo_root / path, repo_root)
        if dotted:
            needles.append(dotted)
    return needles


def _deleted_py_dotted_patterns(entries: list[tuple[str, str]], repo_root: Path) -> list[re.Pattern[str]]:
    """VTS-02: one structural dotted-module-token pattern per D-status .py path (see _deleted_py_dotted_needles).
    Lets a test that imports a deleted module structurally (no textual path/quoted-basename mention required, unlike
    the pre-existing _quoted_token_pattern/relpath match this is purely additive alongside) still be selected."""
    return [_dotted_token_pattern(dotted) for dotted in _deleted_py_dotted_needles(entries, repo_root)]


_SEGMENT_BREAKERS = frozenset("'\"/")


def _data_edge_channel(
    entries: list[tuple[str, str]], repo_root: Path, roots: tuple[str, ...], source: tuple[SourceRoot, ...]
) -> tuple[set[str], set[str], set[str]]:
    """Single-pass scan of tests/**/test_*.py yielding (precise, mention, directory_reference) hits.

    precise: the full candidate PATH appears literally in the text, the candidate's basename
    appears as a whole quoted token (never a bare substring, see _quoted_token_pattern), or --
    VTS-02 -- a deleted .py path's dotted module name appears as a structural identifier-boundary
    token (see _dotted_token_pattern), or a call names a changed file's path role.
    mention / directory_reference: see scripts/checks/deps/affected_channels.py.
    """
    candidates = _data_edge_reference_candidates(entries, roots, source)
    dotted_patterns = _deleted_py_dotted_patterns(entries, repo_root)
    dotted_needles = _deleted_py_dotted_needles(entries, repo_root)
    directory_paths = new_file_reference_dirs(entries, distribution_dirs(repo_root, source))
    if not candidates and not dotted_patterns and not directory_paths:
        return set(), set(), set()
    segment_candidates = [(b, r) for b, r in candidates if not _SEGMENT_BREAKERS.intersection(b)]
    other_candidates = [(b, r) for b, r in candidates if _SEGMENT_BREAKERS.intersection(b)]
    return scan_reference_channels(
        repo_root,
        roots,
        path_literals=[relpath for _basename, relpath in candidates],
        quoted_patterns=[_quoted_token_pattern(basename) for basename, _relpath in other_candidates] + dotted_patterns,
        mention_basenames=[basename for basename, _relpath in candidates],
        directory_paths=directory_paths,
        quoted_needles=[basename for basename, _relpath in other_candidates] + dotted_needles,
        segment_patterns=[(basename, _quoted_token_pattern(basename)) for basename, _relpath in segment_candidates],
        role_names=roles_naming(relpath for _basename, relpath in candidates),
    )


_AUTOUSE_RE = re.compile(r"autouse\s*=\s*True")


def _is_root_conftest(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == f"{root}/conftest.py" for root in roots)


def _is_forcing_conftest(path: str, repo_root: Path, roots: tuple[str, ...]) -> bool:
    """VTS-03: a conftest FORCES its subtree into protected/uncapped scope if it is the root
    tests/conftest.py (whose fixtures apply repo-wide, so its subtree IS the whole suite) or its
    text declares an autouse fixture (autouse=True applies to every test collected under it, so a
    change can alter EVERY test's behavior in its subtree, not just tests that import it)."""
    if _is_root_conftest(path, roots):
        return True
    try:
        text = (repo_root / path).read_text(encoding="utf-8")
    except OSError:
        return False
    return _AUTOUSE_RE.search(text) is not None


def _conftest_subtree_channel(
    entries: list[tuple[str, str]], repo_root: Path, roots: tuple[str, ...]
) -> tuple[set[str], set[str]]:
    """A changed (added/modified) tests/**/conftest.py selects every test_*.py in its subtree --
    pytest imports a conftest for every test collected beneath it, a real structural dependency,
    not a heuristic, so BOTH buckets returned here are protected/uncapped by the caller (W2-D,
    amends VTS-03).

    Returns (forcing_hits, structural_hits), split purely for PROVENANCE: forcing_hits come from
    the root tests/conftest.py or an autouse-fixture-bearing conftest, where every test's
    *behavior* (not just its import graph) can change -- kept as its own channel
    (conftest_subtree_forced) since that distinction stays meaningful even though both buckets
    are now equally uncapped. structural_hits are every other (non-forcing) sub-conftest --
    previously the cappable "ordinary" channel; W2-D promotes it because a change there can still
    break every test file that imports it, autouse or not."""
    forcing: set[str] = set()
    structural: set[str] = set()
    for status, path in entries:
        if status not in _ADDED_OR_MODIFIED:
            continue
        if Path(path).name != "conftest.py":
            continue
        if not path.startswith(tuple(root + "/" for root in roots)):
            continue
        conftest_dir = (repo_root / path).parent
        if not conftest_dir.is_dir():
            continue
        bucket = forcing if _is_forcing_conftest(path, repo_root, roots) else structural
        for test_file in sorted(conftest_dir.rglob("test_*.py")):
            bucket.add(test_file.relative_to(repo_root).as_posix())
    return forcing, structural


def _residue_keep_set(
    residue_pool: set[str], distance: dict[str, int], protected_size: int, cap: int
) -> tuple[set[str], int | None]:
    """Which transitive-residue members survive the cap, and the deepest import distance kept.

    Decision 135 fixes WHICH channel is cappable (only this one) and that overflow defers loudly;
    the budget arithmetic below is the implementation's.

    1. FIXED BUDGET -- the residue holds its OWN cap-sized budget, not `cap - protected_size`. The
       cap bounds the transitive tail; it must not shrink as the protected channels' recall
       improves, because that EVICTS residue an earlier revision kept (measured: promoting one
       channel plus a graph edge fix dropped 3 of 4 pinned registry driver tests).
    2. LAYER-ATOMIC, NEAREST-FIRST -- members rank by import distance and the budget cuts on a
       DISTANCE boundary, whole BFS layers at a time. One layer's members carry identical relevance
       evidence, so splitting a layer decides coverage by filename.
    3. NO-REGRESSION FLOOR -- what the superseded `cap - protected_size` alphabetical accounting
       would have kept is kept too, making the switch additive by construction, not by measurement.
    """
    if not residue_pool:
        return set(), None
    by_distance: dict[int, list[str]] = {}
    for path in residue_pool:
        by_distance.setdefault(distance.get(path, _UNRANKED_DISTANCE), []).append(path)
    kept: set[str] = set()
    depth = max(by_distance)
    for layer in sorted(by_distance):
        kept.update(by_distance[layer])
        if len(kept) >= cap:
            depth = layer
            break
    return kept | set(sorted(residue_pool)[: max(cap - protected_size, 0)]), depth


def _default_edited_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _git_text(repo_root: Path, *args: str) -> str:
    result = _common.run(["git", *args], capture_output=True, text=True, encoding="utf-8", cwd=repo_root)
    if result.returncode != 0:
        raise TestRootsError(f"git {args[0]} failed while reading the base testpaths")
    return result.stdout


def _base_roots(repo_root: Path) -> tuple[str, ...]:
    """The declared test roots at the diff base (Decision 159's one base resolver), so a PR cannot narrow its own
    selection by editing testpaths. A base with no pyproject.toml or no testpaths contributes nothing; an unreadable
    or invalid base raises TestRootsError (fail closed, the loud fallback runs)."""
    base = _common.status_diff_base(repo_root)
    if base is None:
        raise TestRootsError("no diff base resolves, so the base testpaths cannot be read")
    if not _git_text(repo_root, "ls-tree", base, "--", PYPROJECT_REL).strip():
        return ()
    result = roots_from_pyproject_text(_git_text(repo_root, "show", f"{base}:{PYPROJECT_REL}"), repo_root)
    if result.state == "invalid":
        raise TestRootsError(f"base {result.reason}")
    return result.roots


def _resolve_roots(repo_root: Path, entries: list[tuple[str, str]]) -> tuple[str, ...]:
    head = declared_test_roots(repo_root)
    if head.state != "declared":
        raise TestRootsError(head.reason)
    if not any(path == PYPROJECT_REL for _status, path in entries):
        return head.roots
    return collapse_roots(head.roots + _base_roots(repo_root))


def _all_test_modules(repo_root: Path, roots: tuple[str, ...]) -> set[str]:
    return {
        path.relative_to(repo_root).as_posix()
        for root in roots
        for path in sorted((repo_root / root).rglob("test_*.py"))
        if "__pycache__" not in path.parts and path.is_file()
    }


def _current_sha(repo_root: Path) -> str:
    result = _common.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", cwd=repo_root)
    return result.stdout.strip() if result.returncode == 0 else "unknown"


def _empty_manifest(
    sha: str, entries: list[tuple[str, str]], edited_set: list[str], elapsed: float, cap: int
) -> dict[str, Any]:
    return {
        "sha": sha,
        "diff": [{"status": status, "path": path} for status, path in entries],
        "edited_set": edited_set,
        "selected": edited_set,
        "provenance": dict.fromkeys(edited_set, "edited_set"),
        "channels": {name: len(edited_set) if name == "edited_set" else 0 for name in CHANNEL_NAMES},
        "capped": False,
        "deferred": [],
        "cap": cap,
        "residue_budget": cap,
        "residue_ranking": _RESIDUE_RANKING,
        "residue_kept_depth": None,
        "full_suite_forced": False,
        "timings": {"total_s": elapsed},
    }


def derive_affected_tests(
    diff_entries: list[tuple[str, str]],
    *,
    repo_root: Path | None = None,
    cap: int = CAP,
) -> dict[str, Any]:
    """Derive the live affected test-selection set for one --pre run.

    diff_entries: the status-aware diff (scripts.checks._common.get_status_aware_diff()) --
    (status, path) tuples covering A/M/D and untracked ("??") paths.

    Returns {"selected": [...], "manifest": {...}}. NEVER reads any prior manifest (the manifest
    is output-only); on an internal exception, falls back to the edited-set with a loud warning.
    """
    t0 = time.monotonic()
    root = repo_root if repo_root is not None else _common.ROOT
    entries = list(diff_entries)
    sha = _current_sha(root)

    roots: tuple[str, ...] | None
    roots_error: TestRootsError | None = None
    try:
        roots = _resolve_roots(root, entries)
    except TestRootsError as exc:
        roots, roots_error = None, exc
    if roots is not None:
        edited_re = edited_test_re(roots)
        edited_set = sorted({path for status, path in entries if status in _ADDED_OR_MODIFIED and edited_re.match(path)})
    else:
        edited_set = sorted({path for status, path in entries if status in _ADDED_OR_MODIFIED and _default_edited_test(path)})

    if not entries:
        manifest = _empty_manifest(sha, entries, edited_set, time.monotonic() - t0, cap)
        return {"selected": edited_set, "manifest": manifest}

    try:
        if roots is None:
            raise roots_error or TestRootsError("testpaths are not declared")
        source = require_source_roots(root)
        changed_tests_helper_files = [
            path for status, path in entries if status in _ADDED_OR_MODIFIED and _is_changed_tests_helper_py(path, roots)
        ]
        changed_source_files = [
            path for status, path in entries if status in _ADDED_OR_MODIFIED and _is_changed_source_py(path, roots, source)
        ] + changed_tests_helper_files

        direct, transitive, residue_distance = _import_closure_channel(changed_source_files, root, roots)
        direct |= _tests_tree_import_closure_channel(changed_tests_helper_files, root, roots)
        precise_hits, mention_hits, directory_hits = _data_edge_channel(entries, root, roots, source)
        mirror_hits = _mirror_map_channel(changed_source_files, root)
        conftest_forced_hits, conftest_structural_hits = _conftest_subtree_channel(entries, root, roots)
        full_suite_forced = any(status in _ADDED_OR_MODIFIED and _is_root_conftest(path, roots) for status, path in entries)
        if full_suite_forced:
            conftest_forced_hits |= _all_test_modules(root, roots)

        channel_sets: dict[str, set[str]] = {
            "edited_set": set(edited_set),
            "import_closure_direct": direct,
            "data_edge": precise_hits,
            "mirror_map": mirror_hits,
            "data_edge_mention": mention_hits,
            "directory_reference": directory_hits,
            "conftest_subtree_forced": conftest_forced_hits,
            "conftest_subtree_structural": conftest_structural_hits,
            "import_closure_transitive": transitive,
        }
        protected = set().union(*(channel_sets[name] for name in _PROTECTED_CHANNELS))
        residue_pool = transitive - protected

        kept_set, kept_depth = _residue_keep_set(residue_pool, residue_distance, len(protected), cap)
        kept_residue = sorted(kept_set)
        deferred_residue = sorted(residue_pool - kept_set)

        provenance: dict[str, str] = {}
        for name in _PROTECTED_CHANNELS:
            for p in sorted(channel_sets[name]):
                provenance.setdefault(p, name)
        for p in kept_residue:
            provenance.setdefault(p, "import_closure_transitive")

        selected = sorted(protected | kept_set)
        capped = bool(deferred_residue)

        if capped:
            print(
                f"\n=== AFFECTED-SET CAP: deferring {len(deferred_residue)} transitive-residue "
                f"test module(s) beyond import distance {kept_depth} (residue budget={cap}, "
                f"ranked {_RESIDUE_RANKING}) -- the full post-merge tier still covers these ==="
            )
            for p in deferred_residue:
                print(f"  DEFERRED (transitive residue): {p}")

        manifest = {
            "sha": sha,
            "diff": [{"status": status, "path": path} for status, path in entries],
            "edited_set": edited_set,
            "selected": selected,
            "provenance": provenance,
            "channels": {name: len(hits) for name, hits in channel_sets.items()},
            "capped": capped,
            "deferred": deferred_residue,
            "cap": cap,
            "residue_budget": cap,
            "residue_ranking": _RESIDUE_RANKING,
            "residue_kept_depth": kept_depth,
            "full_suite_forced": full_suite_forced,
            "timings": {"total_s": time.monotonic() - t0},
        }
        return {"selected": selected, "manifest": manifest}
    except Exception as exc:  # noqa: BLE001 -- Decision 55: fail loud, fall back, never crash --pre
        print(
            f"\n=== AFFECTED-SET DERIVATION FAILED -- FALLING BACK TO EDITED-SET (Decision 55) ===\n"
            f"{exc!r}\nSelection: the edited-set only ({len(edited_set)} file(s)). "
            "This is a LOUD fallback, not a silent shrink."
        )
        manifest = _empty_manifest(sha, entries, edited_set, time.monotonic() - t0, cap)
        manifest["fallback"] = True
        manifest["fallback_reason"] = repr(exc)
        return {"selected": edited_set, "manifest": manifest}


def _upload_manifest_best_effort(manifest: dict[str, Any]) -> None:
    """Best-effort S3 upload of the selection manifest (Decision 55: LOUD skip, never silent,
    never raising -- and never counted against the 5-min fast-tier budget assertion). Lazily
    imports boto3 so the no-creds fast tier (requirements-fast.txt omits boto3) degrades
    gracefully instead of breaking --pre."""
    bucket = os.environ.get("S3_LOG_BUCKET", "").strip()
    if not bucket:
        print("Selection manifest: S3_LOG_BUCKET not set -- skipping best-effort S3 upload (loud skip).")
        return
    try:
        import boto3  # noqa: PLC0415
    except ImportError:
        print("Selection manifest: boto3 not installed -- skipping best-effort S3 upload (loud skip, Decision 55).")
        return
    try:
        from scripts.aws_profile import resolve_aws_profile  # noqa: PLC0415

        profile = resolve_aws_profile(default="agent_platform")
        session = boto3.Session(profile_name=profile) if profile else boto3.Session()
        client = session.client("s3", region_name="eu-west-2")
        sha = manifest.get("sha", "unknown")
        key = f"ci/selection/{sha}/selection-manifest.json"
        client.put_object(Bucket=bucket, Key=key, Body=json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
        print(f"Selection manifest uploaded to s3://{bucket}/{key}")
    except Exception as exc:  # noqa: BLE001 -- Decision 55: loud skip, never raise (best-effort/async)
        print(f"Selection manifest: best-effort S3 upload failed -- loud skip (Decision 55): {exc!r}")


def write_manifest(manifest: dict[str, Any], *, repo_root: Path | None = None) -> Path:
    """Local, best-effort write of the selection manifest (Decision 55: LOUD skip, never silent,
    never raising) -- an observability artifact must never crash the --pre gate on a local disk
    I/O error. Still write-only: the manifest is NEVER read back as a selection input.

    Split out of emit_manifest so it can be called a SECOND time, late in a --pre run, once a
    block only computable at the end (the `budget` block attached by scripts/validate.py's
    trailing budget-assertion scaffold) has been added. That second call rewrites ONLY the local
    copy, which has two consequences worth stating rather than leaving for a future ingester:
      - emit_manifest's best-effort S3 upload runs on the FIRST write, so the uploaded copy for a
        given SHA never carries the budget block; the local copy (which ci.yml's pr-validate job
        uploads as the `selection-manifest` artifact at `if: always()`) is the authoritative one
        for budget outcomes.
      - on any early-exit path -- an abort before the budget assertion is reached -- the local
        copy is likewise the pre-budget one, i.e. it has no `budget` key at all. That absence is
        a distinguishable "run aborted" state, not a zero.

    repo_root=None (the production default) resolves the write target through the patchable
    DEBUG_MANIFEST_PATH module constant (VTS-06), read INSIDE this body on EVERY call so a test
    fixture's redirect (tests/conftest.py's autouse _isolate_selection_manifest) covers the late
    second write too -- binding it as a default argument would capture the constant at import
    time and let the test suite write into the repo's tracked logs/debug/. An explicit repo_root
    is honoured verbatim, unaffected by the constant.
    """
    manifest_path = (
        sys.modules[__name__].DEBUG_MANIFEST_PATH
        if repo_root is None
        else repo_root / "logs" / "debug" / "selection-manifest.json"
    )
    try:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    except OSError as exc:
        print(f"Selection manifest: local write to {manifest_path} failed -- loud skip (Decision 55): {exc!r}")
    return manifest_path


def emit_manifest(manifest: dict[str, Any], *, repo_root: Path | None = None) -> Path:
    """Print, write (gitignored path, via write_manifest), and best-effort-upload the manifest.

    The manifest is NEVER read back as a selection input -- this function is write/print-only.
    The print and S3 legs are emit-only: a late second write goes through write_manifest directly
    so the console is not re-spammed and the upload is not repeated (see write_manifest's note on
    the resulting local/S3 asymmetry).
    """
    print("\n=== Affected-set selection manifest ===")
    print(json.dumps(manifest, indent=2, sort_keys=True))
    manifest_path = write_manifest(manifest, repo_root=repo_root)
    _upload_manifest_best_effort(manifest)
    return manifest_path
