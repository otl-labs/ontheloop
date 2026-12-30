"""Mirror home for scripts/ops_portal/closure_gate.py (Decision 186, PLAN-escape-closure-obligation).

Exercises the gate body directly: the escape-classified predicate over existing UNION merged
context, the four `<kind>:<ref>` artifact kinds resolving present/absent, the FIX-BOUND leg (a
resolvable artifact whose defining file is untouched by the fix commit is refused), check:'s
TIER-fact requirement (never bare registry membership), the fixture: tests/fixtures/ root
constraint, the waiver grammar as CATEGORY MEMBERSHIP, and the contract-parity assertion that this
module's vocabularies equal docs/contracts/ci-rca-lifecycle.yaml::closure_obligation's.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from scripts.ops_portal.closing_record_gate import assert_acceptance_verdict, assert_closure_basis
from scripts.ops_portal.closure_basis import (
    CLOSURE_BASES,
    MONITOR_CLEARED,
    SYNTHETIC_PROBE,
    SYNTHETIC_PROBE_FINGERPRINT,
    attested_record_for,
    basis_record_for,
)
from scripts.ops_portal.closure_gate import (
    ACCEPTANCE_VERDICTS,
    ARTIFACT_KINDS,
    FAILS,
    HOLDS,
    KIND_STRENGTH,
    WAIVER_CATEGORIES,
    AcceptanceVerdictRefused,
    _bound_statuses,
    _fix_commit_touches,
    _fixture_kind_fact,
    _resolved_set,
    changed_files,
    closure_stamps_applicable,
    is_escape_classified,
    is_valid_waiver,
    parse_context_json,
    resolve_closure_artifact,
)
from scripts.paths import contract, current, role_rel


def _head() -> str:
    from scripts.ops_portal.ci_rca_lifecycle import current_commit_sha

    sha = current_commit_sha()
    assert sha, "git rev-parse HEAD must resolve inside the test environment"
    return sha


class TestIsEscapeClassified:
    def test_escape_class_set(self) -> None:
        assert is_escape_classified({"escape_class": "no-edge"}) is True

    def test_detection_gap_escape_mode_undetermined_counts_as_set(self) -> None:
        assert is_escape_classified({"detection_gap": {"escape_mode": "undetermined"}}) is True

    def test_neither_set_is_false(self) -> None:
        assert is_escape_classified({}) is False
        assert is_escape_classified({"detection_gap": {}}) is False


class TestArtifactResolution:
    def test_named_artifact_absent_on_main_is_refused(self) -> None:
        """The known-bad fixture: a named artifact that does not exist on main never resolves,
        regardless of a well-formed fix sha."""
        assert resolve_closure_artifact("shard:this-shard-id-does-not-exist-on-main", _head()) is False

    def test_check_kind_requires_pre_tier_not_membership(self) -> None:
        """check:<name> resolves against Entry.pre, never bare _ALL_ENTRIES membership -- a
        registered entry with pre=False does not discharge the obligation. Without this the gate
        is vacuous for the 50/92 tier_misplaced escapes, whose catching check is already
        registered before any fix lands."""
        from scripts.checks import registry

        assert "validate_requirements" in registry._ALL_ENTRIES
        assert registry._ALL_ENTRIES["validate_requirements"].pre is False
        assert resolve_closure_artifact("check:validate_requirements", _head()) is False

        # A pre=True entry is a DIFFERENT refusal reason (the fix-bound leg, tested separately) --
        # this asserts the tier fact itself is real, not merely that the whole path is inert.
        assert "validate_workflow_agent_safety" in registry._ALL_ENTRIES
        assert registry._ALL_ENTRIES["validate_workflow_agent_safety"].pre is True

    def test_artifact_not_touched_by_fix_commit_is_refused(self, tmp_path) -> None:  # noqa: ANN001
        """A resolvable artifact (kind-fact holds) whose defining file was NOT touched by the
        named fix commit is refused; an unresolvable sha refuses too (fail closed, Decision 55)."""
        # kind-fact holds (the shard file exists), but the fix commit never touched it.
        repo, sha = _commit_paths(tmp_path, ["other.txt"])
        shard = repo / role_rel("verification_registry") / "entries" / "acceptance-literal-lint-guard.yaml"
        shard.parent.mkdir(parents=True)
        shard.write_text("x\n", encoding="utf-8")
        assert resolve_closure_artifact("shard:acceptance-literal-lint-guard", sha, root=repo) is False
        # an unresolvable / garbage sha refuses regardless of kind-fact.
        assert resolve_closure_artifact("shard:acceptance-literal-lint-guard", "0" * 40) is False
        # no fix sha at all on the artifact route is refused.
        assert resolve_closure_artifact("shard:acceptance-literal-lint-guard", None) is False
        assert resolve_closure_artifact("shard:acceptance-literal-lint-guard", "") is False

    def test_fixture_kind_requires_tests_fixtures_root(self) -> None:
        """fixture:<path> must name a path under tests/fixtures/; fixture:README.md resolves as
        a path on disk but does not discharge the obligation -- unconstrained, it would DEPRESS
        the Decision 186 reversal-condition (a) waiver rate by counting on the artifact side for
        free."""
        assert (current().project_root / "README.md").is_file()
        holds, defining = _fixture_kind_fact("README.md", current().project_root)
        assert holds is False
        assert defining == []

        holds, defining = _fixture_kind_fact("tests/fixtures/__init__.py", current().project_root)
        assert holds is True
        assert defining == ["tests/fixtures/__init__.py"]

        assert resolve_closure_artifact("fixture:README.md", "0" * 40) is False

    def test_bare_rec_id_never_resolves(self) -> None:
        """A bare 'rec-NNN' token is not `<kind>:<ref>`-shaped and simply fails to parse -- the
        gate never dereferences a rec id, so no rec-to-rec pointer is even expressible."""
        assert resolve_closure_artifact("rec-3132", _head()) is False


class TestWaiverGrammar:
    def test_unknown_waiver_category_is_refused(self) -> None:
        """Membership, not shape, is the acceptance bar -- a well-shaped but off-vocabulary
        category is refused, or Decision 186 point 8's ratchet is defeatable by typing a new
        category into a string."""
        assert is_valid_waiver("made_up_category_nobody_ratified", "a perfectly good reason string") is False

    def test_duplicate_of_is_not_a_waiver_category(self) -> None:
        """HUMAN RULING, BINDING: duplicate_of is excluded from WAIVER_CATEGORIES entirely -- a
        duplicate asserts an artifact is OWED, never that one is infeasible."""
        assert "duplicate_of" not in WAIVER_CATEGORIES
        assert is_valid_waiver("duplicate_of", "master rec carries the fix") is False

    def test_empty_reason_is_refused(self) -> None:
        assert is_valid_waiver("environment_only", "") is False
        assert is_valid_waiver("environment_only", "   ") is False

    def test_well_formed_waiver_is_valid(self) -> None:
        assert is_valid_waiver("stale_no_recurrence", "last_seen=2026-01-01, created=2025-12-01") is True

    def test_waiver_vocabulary_is_the_ratified_seed_set(self) -> None:
        """WAIVER_CATEGORIES is EXACTLY the four-member ratified seed set -- an exact-set
        assertion, not a superset check, so a fifth category cannot be added without failing this
        test (Decision 186 point 8: adding a category is a numbered-Decision event)."""
        assert WAIVER_CATEGORIES == frozenset(
            {"stale_no_recurrence", "environment_only", "no_premerge_gate_by_design", "risk_accepted"}
        )


class TestStampApplicability:
    def test_escape_classified_implies_stampable(self) -> None:
        """CONTAINMENT (Decision 186 point 8's fourth weakening form): every raw context_v2_json
        cell that parses to an escape-classified ctx is stampable -- so the fix-commit binding a
        closing update_rec threads can never be silently dropped for an escape-classified rec. A
        future widening of closure_stamps_applicable that drops this containment would defeat the
        ratchet by letting an escape-classified rec's own closing write skip closure_fix_sha.
        Checked over both raw-string and already-parsed-dict inputs (the two call-site shapes)
        and both is_escape_classified triggers (escape_class and detection_gap.escape_mode)."""
        escape_classified_raws = [
            json.dumps({"escape_class": "no-edge"}),
            json.dumps({"detection_gap": {"escape_mode": "undetermined"}}),
            {"escape_class": "capped"},
            {"detection_gap": {"escape_mode": "tier_misplaced"}},
        ]
        for raw in escape_classified_raws:
            assert is_escape_classified(parse_context_json(raw)) is True
            assert closure_stamps_applicable(raw) is True

        # The converse does not hold -- stampable never implies escape-classified; this is a
        # one-directional containment, not an equivalence.
        non_escape_raw = json.dumps({"last_seen": "2026-01-01"})
        assert closure_stamps_applicable(non_escape_raw) is True
        assert is_escape_classified(parse_context_json(non_escape_raw)) is False


class TestAcceptanceVerdict:
    """Decision 201: assert_acceptance_verdict refuses every non-holds or mis-keyed record, and
    an absent one on a move into a bound status -- the predicate half of the single update_rec enforcement site."""

    _REC_ID = "rec-1234"
    _ACCEPTANCE = "grep -q foo bar.py"
    _SHA256 = hashlib.sha256(_ACCEPTANCE.encode("utf-8")).hexdigest()
    _CLOSING_SHA = "deadbeef"

    def _holds_record(self, **overrides) -> dict:
        record = {
            "rec_id": self._REC_ID,
            "sha": self._CLOSING_SHA,
            "acceptance_sha256": self._SHA256,
            "verdict": HOLDS,
            "source": "static",
            "arm": "pass",
        }
        record.update(overrides)
        return record

    def test_absent_record_refused_on_first_close(self) -> None:
        for status in sorted(_bound_statuses()):
            with pytest.raises(AcceptanceVerdictRefused, match="carries no record"):
                assert_acceptance_verdict("open", status, self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, None)

    def test_holds_record_correctly_keyed_passes(self) -> None:
        assert_acceptance_verdict("open", "closed", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, self._holds_record())

    def test_non_holds_verdict_refused(self) -> None:
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "open", "closed", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, self._holds_record(verdict=FAILS)
            )

    def test_mismatched_rec_id_refused(self) -> None:
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "open", "closed", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, self._holds_record(rec_id="rec-9999")
            )

    def test_mismatched_acceptance_sha256_refused(self) -> None:
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "open",
                "closed",
                self._REC_ID,
                self._ACCEPTANCE,
                self._CLOSING_SHA,
                self._holds_record(acceptance_sha256="stale"),
            )

    def test_mismatched_sha_refused_even_though_record_carries_a_sha(self) -> None:
        """Load-bearing: the record's OWN sha field disagreeing with the independently-supplied
        closing_sha is refused -- proving closing_sha is a caller-supplied gate input, never read
        back out of the record itself (a self-comparison would make this arm vacuously true)."""
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "open",
                "closed",
                self._REC_ID,
                self._ACCEPTANCE,
                self._CLOSING_SHA,
                self._holds_record(sha="some-other-sha"),
            )

    def test_status_preserving_write_with_absent_record_is_a_noop(self) -> None:
        assert_acceptance_verdict("open", "open", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, None)
        assert_acceptance_verdict("closed", "closed", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, None)

    def test_invalid_record_refused_on_reclose(self) -> None:
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "closed", "closed", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, self._holds_record(verdict=FAILS)
            )

    def test_invalid_record_refused_on_second_hop(self) -> None:
        with pytest.raises(AcceptanceVerdictRefused):
            assert_acceptance_verdict(
                "declined", "superseded", self._REC_ID, self._ACCEPTANCE, self._CLOSING_SHA, self._holds_record(verdict=FAILS)
            )


class TestContractParity:
    def test_closure_vocabularies_match_contract(self) -> None:
        """The kind, kind-strength and category vocabularies in closure_gate.py equal those
        declared in docs/contracts/ci-rca-lifecycle.yaml::closure_obligation -- contract-code
        drift fails rather than silently diverging."""
        contract = yaml.safe_load(
            (current().project_root / "docs" / "contracts" / "ci-rca-lifecycle.yaml").read_text(encoding="utf-8")
        )
        obligation = contract["closure_obligation"]

        assert set(obligation["artifact_kinds"]) == ARTIFACT_KINDS
        assert list(obligation["kind_strength"]) == list(KIND_STRENGTH)
        assert set(obligation["waiver_categories"]) == WAIVER_CATEGORIES
        assert "duplicate_of" not in obligation["waiver_categories"]

    def test_stamp_precondition_call_sites_match_importers(self) -> None:
        """The contract's closure_obligation.stamp_precondition.call_sites list equals, in BOTH
        directions, the set of scripts/**/*.py files that IMPORT closure_stamps_applicable --
        resolved via ast.parse (an ImportFrom naming the symbol, or an Import of
        scripts.ops_portal.closure_gate paired with an attribute reference), NEVER a textual
        mention -- which would count this very test and every docstring as a false member."""
        contract = yaml.safe_load(
            (current().project_root / "docs" / "contracts" / "ci-rca-lifecycle.yaml").read_text(encoding="utf-8")
        )
        declared = set(contract["closure_obligation"]["stamp_precondition"]["call_sites"])

        importers: set[str] = set()
        for path in sorted((current().project_root / "scripts").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(current().project_root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError:
                continue
            imports_symbol = False
            imports_module = False
            uses_module_attr = False
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.module == "scripts.ops_portal.closure_gate" and any(
                        alias.name == "closure_stamps_applicable" for alias in node.names
                    ):
                        imports_symbol = True
                elif isinstance(node, ast.Import):
                    if any(alias.name == "scripts.ops_portal.closure_gate" for alias in node.names):
                        imports_module = True
                elif isinstance(node, ast.Attribute) and node.attr == "closure_stamps_applicable":
                    uses_module_attr = True
            if imports_symbol or (imports_module and uses_module_attr):
                importers.add(rel)

        assert importers == declared, (
            f"declared-but-not-importing: {sorted(declared - importers)}; "
            f"importing-but-undeclared: {sorted(importers - declared)}"
        )


def _throwaway_commit(tmp_path) -> tuple:  # noqa: ANN001
    """A tiny, self-contained real git repo with one known commit touching a.txt and b.txt.

    Deliberately NEVER uses this checkout's own HEAD: a `pull_request`-triggered CI run checks
    out a synthetic two-parent merge commit, and `git diff-tree` lists NOTHING for a true merge
    commit by default (the exact gotcha rec-3775's merge-leg gate itself guards against) -- an
    ambient-HEAD-based test would pass locally (a normal single-parent commit) and fail in CI.
    Mirrors the throwaway-repo pattern in tests/verification_graduation/conftest.py.
    """
    import subprocess

    repo = tmp_path / "throwaway"
    repo.mkdir()

    def _git(args: list[str]) -> subprocess.CompletedProcess:
        result = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, f"git {args} failed: {result.stderr}"
        return result

    _git(["init", "-q"])
    _git(["config", "user.email", "test@example.com"])
    _git(["config", "user.name", "Test"])
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    _git(["add", "-A"])
    _git(["commit", "-q", "-m", "initial"])
    (repo / "a.txt").write_text("hello again\n", encoding="utf-8")
    (repo / "b.txt").write_text("new file\n", encoding="utf-8")
    _git(["add", "-A"])
    _git(["commit", "-q", "-m", "second"])
    sha = _git(["rev-parse", "HEAD"]).stdout.strip()
    return repo, sha


class TestChangedFiles:
    """rec-3775's DRY extraction: changed_files(sha, root) is the sole diff-tree call site, and
    _fix_commit_touches keeps its fail-closed behaviour through the delegation (behaviour-
    preserving, not a new capability)."""

    def test_returns_the_commits_changed_paths(self, tmp_path) -> None:  # noqa: ANN001
        repo, sha = _throwaway_commit(tmp_path)
        touched = changed_files(sha, repo)
        assert touched == {"a.txt", "b.txt"}

    def test_none_sha_returns_none(self) -> None:
        assert changed_files(None, current().project_root) is None
        assert changed_files("", current().project_root) is None

    def test_unresolvable_sha_returns_none(self) -> None:
        assert changed_files("0" * 40, current().project_root) is None

    def test_fix_commit_touches_still_fail_closed_on_unresolvable_sha(self) -> None:
        assert _fix_commit_touches(["some/file.py"], "0" * 40, current().project_root) is False
        assert _fix_commit_touches(["some/file.py"], None, current().project_root) is False

    def test_fix_commit_touches_still_intersects_real_changed_set(self, tmp_path) -> None:  # noqa: ANN001
        repo, sha = _throwaway_commit(tmp_path)
        assert _fix_commit_touches(["a.txt"], sha, repo) is True
        assert _fix_commit_touches(["this/path/was/never/touched.py"], sha, repo) is False


def _commit_paths(tmp_path, paths: list[str]) -> tuple:  # noqa: ANN001
    """A throwaway repo whose last commit adds exactly `paths` (the fix commit under test)."""
    import subprocess

    repo = tmp_path / "track_repo"
    repo.mkdir()

    def _git(args: list[str]) -> str:
        result = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, f"git {args} failed: {result.stderr}"
        return result.stdout.strip()

    _git(["init", "-q"])
    _git(["config", "user.email", "test@example.com"])
    _git(["config", "user.name", "Test"])
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(["add", "-A"])
    _git(["commit", "-q", "-m", "initial"])
    for rel in paths:
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x\n", encoding="utf-8")
    _git(["add", "-A"])
    _git(["commit", "-q", "-m", "fix"])
    return repo, _git(["rev-parse", "HEAD"])


class TestConfirmedRepairTrack:
    """Decision 226 cl.1: the confirmed track is read from the fix commit's diff, never from the agent."""

    def test_tests_only_commit_is_test_defect(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, sha = _commit_paths(tmp_path, ["tests/test_a.py", "tests/sub/test_b.py"])
        assert confirmed_repair_track(sha, repo) == "test_defect"

    def test_bookkeeping_paths_are_ignored(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, sha = _commit_paths(
            tmp_path, ["tests/test_a.py", "docs/plans/PLAN-x.yaml", role_rel("verification_registry") + "entries/x.yaml"]
        )
        assert confirmed_repair_track(sha, repo) == "test_defect"

    def test_former_folder_shard_is_bookkeeping(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, sha = _commit_paths(tmp_path, ["tests/test_a.py", "config/agent/verification_registry/entries/x.yaml"])
        assert confirmed_repair_track(sha, repo) == "test_defect"

    def test_source_plus_tests_is_product_regression(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, sha = _commit_paths(tmp_path, ["scripts/foo.py", "tests/test_a.py"])
        assert confirmed_repair_track(sha, repo) == "product_regression"

    def test_plans_only_commit_is_unset(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, sha = _commit_paths(tmp_path, ["docs/plans/PLAN-x.yaml"])
        assert confirmed_repair_track(sha, repo) is None

    def test_unresolvable_sha_is_unset(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_repair_track

        repo, _ = _commit_paths(tmp_path, ["tests/test_a.py"])
        assert confirmed_repair_track("0" * 40, repo) is None
        assert confirmed_repair_track(None, repo) is None

    def test_constants_match_contract(self) -> None:
        from scripts.ops_portal import closure_gate

        policy = yaml.safe_load(contract("red-main-recovery.yaml").read_text(encoding="utf-8"))["recovery_policy"]
        assert closure_gate._TEST_PATH_PREFIX == policy["test_path_prefix"]
        assert list(closure_gate.bookkeeping_prefixes()) == policy["bookkeeping_prefixes"]

    def test_stamp_only_for_ci_rca(self, tmp_path) -> None:  # noqa: ANN001
        from scripts.ops_portal.closure_gate import confirmed_track_stamp

        repo, sha = _commit_paths(tmp_path, ["tests/test_a.py"])
        assert confirmed_track_stamp("ci_rca", sha, repo) == {"repair_track_confirmed": "test_defect"}
        assert confirmed_track_stamp("executor", sha, repo) == {}
        assert confirmed_track_stamp("ci_rca", "0" * 40, repo) == {}

    def test_stamp_fixed_by_sha_writes_confirmed_track_in_same_call(self) -> None:
        from unittest.mock import patch

        from scripts.ops_portal.ci_rca_lifecycle import stamp_fixed_by_sha

        existing = {"id": "rec-1", "context_v2_json": json.dumps({"fingerprint": "a" * 64})}
        with (
            patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=existing),
            patch("scripts.ops_data_portal.update_rec") as mock_update,
            patch("scripts.ops_portal.ci_rca_lifecycle.confirmed_repair_track", return_value="test_defect"),
        ):
            stamp_fixed_by_sha("rec-1", "abc1234")
        written = json.loads(mock_update.call_args[0][1]["context_v2_json"])
        assert written["fixed_by_sha"] == "abc1234"
        assert written["repair_track_confirmed"] == "test_defect"

    def test_stamp_fixed_by_sha_leaves_track_unset_when_unresolvable(self) -> None:
        from unittest.mock import patch

        from scripts.ops_portal.ci_rca_lifecycle import stamp_fixed_by_sha

        existing = {"id": "rec-1", "context_v2_json": json.dumps({"fingerprint": "a" * 64})}
        with (
            patch("scripts.ops_data_portal._fetch_rec_from_reader", return_value=existing),
            patch("scripts.ops_data_portal.update_rec") as mock_update,
            patch("scripts.ops_portal.ci_rca_lifecycle.confirmed_repair_track", return_value=None),
        ):
            stamp_fixed_by_sha("rec-1", "abc1234")
        assert "repair_track_confirmed" not in json.loads(mock_update.call_args[0][1]["context_v2_json"])


def test_bound_statuses_read_the_contract(tmp_path) -> None:
    from src.common.ducklake_scd2_schema import STATUS_TRANSITIONS

    tmp_contract = tmp_path / "ops_recommendations.yaml"
    tmp_contract.write_text(
        yaml.safe_dump({"fields": {"status": {"status_sets": {"resolved": ["closed"]}}}}), encoding="utf-8"
    )
    _resolved_set.cache_clear()
    try:
        assert _resolved_set(tmp_contract) == frozenset({"closed"})
        _resolved_set.cache_clear()
        assert _bound_statuses() == STATUS_TRANSITIONS["ops_recommendations"]["resolved"]
    finally:
        _resolved_set.cache_clear()


_NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def _stored(**over) -> dict:  # noqa: ANN003
    row = {
        "id": "rec-1",
        "status": "open",
        "source": "ci_rca",
        "created_timestamp": (_NOW - timedelta(days=60)).isoformat(),
        "context_v2_json": json.dumps({"last_seen": (_NOW - timedelta(days=45)).isoformat()}),
    }
    row.update(over)
    return row


def _basis(existing: dict, *, status: str = "closed", record=None, sha=None, merged_extra=None) -> None:  # noqa: ANN001
    merged = {**existing, "status": status, **(merged_extra or {})}
    assert_closure_basis(existing, merged, "rec-1", sha, basis_record_for("rec-1") if record is None else record, now=_NOW)


def _refused(existing: dict, match: str, **kw) -> None:  # noqa: ANN003
    with pytest.raises(AcceptanceVerdictRefused, match=match):
        _basis(existing, **kw)


def test_basis_closes_inactive_ci_rca_rec() -> None:
    _basis(_stored())


def test_basis_refused_for_active_rec() -> None:
    _refused(_stored(context_v2_json=json.dumps({"last_seen": (_NOW - timedelta(days=5)).isoformat()})), "not inactive")


def test_basis_refused_for_young_rec() -> None:
    _refused(_stored(created_timestamp=(_NOW - timedelta(days=10)).isoformat(), context_v2_json=None), "not inactive")


def test_basis_refused_for_other_source() -> None:
    _refused(_stored(source="planning"), "not ci_rca")


def test_unknown_basis_refused() -> None:
    _refused(_stored(), "unknown basis", record={"rec_id": "rec-1", "basis": "vibes"})


def test_basis_for_other_rec_refused() -> None:
    _refused(_stored(), "names", record=basis_record_for("rec-2"))


def test_basis_with_closing_sha_refused() -> None:
    _refused(_stored(), "commit-bound", sha="abc1234")


def test_basis_on_non_close_refused() -> None:
    _refused(_stored(), "only a close", status="open")


def test_basis_and_verdict_keys_refused() -> None:
    _refused(_stored(), "exactly rec_id and basis", record={**basis_record_for("rec-1"), "verdict": HOLDS})


def test_basis_rechecked_on_reclose() -> None:
    _refused(_stored(status="closed", source="planning"), "not ci_rca")


def test_basis_ignores_write_supplied_last_seen() -> None:
    active = _stored(context_v2_json=json.dumps({"last_seen": (_NOW - timedelta(days=1)).isoformat()}))
    old = json.dumps({"last_seen": (_NOW - timedelta(days=99)).isoformat()})
    _refused(active, "not inactive", merged_extra={"context_v2_json": old})


def test_verdict_record_path_unchanged() -> None:
    existing = _stored()
    with pytest.raises(AcceptanceVerdictRefused, match="acceptance_verdict record"):
        assert_closure_basis(existing, {**existing, "status": "closed"}, "rec-1", None, {"verdict": HOLDS, "rec_id": "rec-1"})
    with pytest.raises(AcceptanceVerdictRefused, match="carries no record"):
        assert_closure_basis(existing, {**existing, "status": "closed"}, "rec-1", None, None)


@pytest.mark.parametrize("before,after", list(itertools.permutations(sorted(_bound_statuses()), 2)))
def test_absent_record_refused_between_bound_statuses(before: str, after: str) -> None:
    existing = {**_stored(), "status": before}
    with pytest.raises(AcceptanceVerdictRefused, match="carries no record"):
        assert_closure_basis(existing, {**existing, "status": after}, "rec-1", None, None)


def test_monitor_cleared_ignores_write_supplied_acceptance() -> None:
    probe = "bin/venv-python -m scripts.backlog_health escalate --dry-run --assert-clear backlog_health_premise_dead"
    existing = {**_stored(source="backlog_health_premise_dead"), "acceptance": "grep -q x y"}
    with pytest.raises(AcceptanceVerdictRefused, match="registered"):
        assert_closure_basis(
            existing,
            {**existing, "status": "closed", "acceptance": probe},
            "rec-1",
            None,
            basis_record_for("rec-1", MONITOR_CLEARED),
        )


def test_closure_bases_disjoint_from_acceptance_verdicts() -> None:
    assert CLOSURE_BASES.isdisjoint(ACCEPTANCE_VERDICTS)


def _attested(rec_id: str = "rec-1", **kw) -> None:  # noqa: ANN003
    _basis(_stored(source="planning"), record=attested_record_for(rec_id, "chat-ok-1", "superseded"), **kw)


def test_attested_record_accepted_on_close() -> None:
    _attested()


def test_attested_record_for_other_rec_refused() -> None:
    with pytest.raises(AcceptanceVerdictRefused, match="names"):
        _attested("rec-2")


def test_attested_record_with_closing_sha_refused() -> None:
    with pytest.raises(AcceptanceVerdictRefused, match="commit-bound"):
        _attested(sha="abc1234")


def test_attested_record_on_non_close_refused() -> None:
    with pytest.raises(AcceptanceVerdictRefused, match="only a close"):
        _attested(status="open")


def test_synthetic_probe_ignores_write_supplied_context() -> None:
    stored = _stored(context_v2_json=json.dumps({"fingerprint": "a" * 64}))
    supplied = json.dumps({"fingerprint": SYNTHETIC_PROBE_FINGERPRINT})
    record = basis_record_for("rec-1", SYNTHETIC_PROBE)
    _refused(stored, "fingerprint", record=record, merged_extra={"context_v2_json": supplied})
