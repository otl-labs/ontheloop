"""rec-4441: the failure-class tally -- the key, which reds count as a return, one class rec per key, reconcile."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.ci_rca import class_tally
from scripts.ci_rca.fingerprint import error_signature_from_junit
from scripts.ci_rca.taxonomy import load_taxonomy
from scripts.ops_portal.ci_rca_runtime import _run_ci_rca_cross_check
from scripts.ops_portal.ci_rca_schema import _PORTAL_OWNED_KEYS, class_key
from tests.fixtures.portal_project import use_portal_root
from tests.fixtures.recs_by_tag_page import recs_by_tag_page

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)
KEY = "tests/checks/test_thing.py"


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def _red(rec_id: str, filed: float, *, closed: float | None = None, key: object = KEY, **extra: object) -> dict:
    ctx: dict = {"class_key": key, "evidence_bundle_ref": {"sha256": "a" * 64}, **extra}
    history = [{"status": "open", "last_updated_timestamp": _ago(filed), "ulid": "1"}]
    if closed is not None:
        history.insert(0, {"status": "closed", "last_updated_timestamp": _ago(closed), "ulid": "2"})
    return {
        "id": rec_id,
        "source": "ci_rca",
        "status": "open" if closed is None else "closed",
        "created_timestamp": _ago(filed),
        "context_v2_json": json.dumps(ctx),
        "history": history,
    }


class _Warehouse:
    """The reader verbs the tally uses, over an in-memory store the portal fakes write to."""

    def __init__(self, reds: list[dict]) -> None:
        self.reds = reds
        self.recs: dict[str, dict] = {}
        self.writes: list[tuple[str, str]] = []

    def current_state(self, table: str, *, row_filter: str) -> list[dict]:
        assert (table, row_filter) == ("ops_recommendations", "source = 'ci_rca'")
        return self.reds

    def named(self, verb: str, **params: str) -> list[dict]:
        if verb == "rec_history":
            return next(r["history"] for r in self.reds if r["id"] == params["id"])
        if verb == "recs_by_tag":
            assert params["status"] == "all"
            return recs_by_tag_page(({"last_updated_timestamp": _ago(0), **r, "id": i} for i, r in self.recs.items()), params)
        assert verb == "recs_by_ids"
        return [dict(self.recs[i]) for i in params["ids"].split(",") if i in self.recs]

    def file_rec(self, fields: dict, context_v2_json: dict) -> str:
        rec_id = f"rec-{900 + len(self.recs)}"
        self.recs[rec_id] = {**fields, "id": rec_id, "context_v2_json": json.dumps(context_v2_json)}
        self.writes.append(("file", rec_id))
        return rec_id

    def update_rec(self, rec_id: str, updates: dict) -> bool:
        self.recs[rec_id].update(updates)
        self.writes.append(("update", rec_id))
        return True

    def tally(self) -> int:
        with (
            patch("scripts.ops_data_portal.file_rec", self.file_rec),
            patch("scripts.ops_data_portal.update_rec", self.update_rec),
        ):
            return class_tally.tally(self, NOW)


def _members(warehouse: _Warehouse, rec_id: str) -> list[str]:
    return json.loads(warehouse.recs[rec_id]["context_v2_json"])["member_reds"]


def _returning() -> list[dict]:
    return [_red("rec-1", 20, closed=19, preventive_action="Pin the fixture."), _red("rec-2", 3)]


def test_preventive_owed_only_when_class_recurs() -> None:
    once = _Warehouse([_red("rec-1", 3), _red("rec-9", 2, key="other")])
    assert once.tally() == 0 and once.writes == []

    still_open = _Warehouse([_red("rec-1", 20), _red("rec-2", 3)])
    assert still_open.tally() == 0 and still_open.writes == []

    closed_later = _Warehouse([_red("rec-1", 20, closed=1), _red("rec-2", 3)])
    assert closed_later.tally() == 0 and closed_later.writes == []

    warehouse = _Warehouse(_returning())
    assert warehouse.tally() == 0
    (rec_id,) = warehouse.recs
    rec = warehouse.recs[rec_id]
    assert (rec["source"], rec["priority"], rec["status"]) == ("workflow-audit", "High", "open")
    assert rec["tags"] == ["ci-rca-recurring-class", class_tally.class_tag(KEY)]
    assert KEY in rec["title"] and KEY in rec["context"]
    assert "rec-1" in rec["context"] and "Pin the fixture." in rec["context"]
    assert rec["file"] == KEY and f"{KEY}::test_prevents_" in rec["acceptance"]
    assert _members(warehouse, rec_id) == ["rec-1", "rec-2"]


def test_an_edit_after_the_close_changes_nothing() -> None:
    edited = _red("rec-1", 20, closed=19)
    edited["history"].insert(0, {"status": "closed", "last_updated_timestamp": _ago(0.5), "ulid": "3"})
    warehouse = _Warehouse([edited, _red("rec-2", 3)])
    assert warehouse.tally() == 0 and len(warehouse.recs) == 1

    reopened_after = _red("rec-1", 20)
    reopened_after["history"].insert(0, {"status": "closed", "last_updated_timestamp": _ago(1), "ulid": "3"})
    warehouse = _Warehouse([reopened_after, _red("rec-2", 3)])
    assert warehouse.tally() == 0 and warehouse.writes == []


@pytest.mark.parametrize("gap,filed", [(90, 1), (91, 0)])
def test_the_window_is_ninety_days(gap: int, filed: int) -> None:
    warehouse = _Warehouse([_red("rec-1", 1 + gap, closed=2), _red("rec-2", 1)])
    assert warehouse.tally() == 0
    assert len(warehouse.recs) == filed


@pytest.mark.parametrize("key", ["", None, 7])
def test_a_red_without_a_usable_key_is_never_counted(key: object) -> None:
    warehouse = _Warehouse([_red("rec-1", 20, closed=19, key=key), _red("rec-2", 3, key=key)])
    assert warehouse.tally() == 0 and warehouse.writes == []


def test_another_return_raises_the_open_rec_to_critical() -> None:
    warehouse = _Warehouse([_red("rec-1", 20, closed=19), _red("rec-2", 10, closed=9)])
    assert warehouse.tally() == 1  # rec-2 is recorded more than 7 days late here
    warehouse.reds.append(_red("rec-3", 2))
    assert warehouse.tally() == 0
    (rec_id,) = warehouse.recs
    assert warehouse.recs[rec_id]["priority"] == "Critical"
    assert _members(warehouse, rec_id) == ["rec-1", "rec-2", "rec-3"]
    assert "rec-3" in warehouse.recs[rec_id]["context"]


def test_a_second_run_changes_nothing() -> None:
    warehouse = _Warehouse(_returning())
    assert warehouse.tally() == 0
    before = list(warehouse.writes)
    assert warehouse.tally() == 0
    assert warehouse.writes == before


def test_the_class_rec_carries_the_newest_reds_escape_fields() -> None:
    newest = _red("rec-2", 3, escape_class="capped", detection_gap={"escape_mode": "tier_misplaced", "other": "x"})
    warehouse = _Warehouse([_red("rec-1", 20, closed=19), newest])
    warehouse.tally()
    (rec,) = warehouse.recs.values()
    blob = json.loads(rec["context_v2_json"])
    assert blob["escape_class"] == "capped" and blob["detection_gap"] == {"escape_mode": "tier_misplaced"}


def test_the_portal_accepts_the_class_rec(tmp_path: Path) -> None:
    import scripts.ops_data_portal as portal

    warehouse = _Warehouse(_returning())
    parameters = class_tally.load_parameters()
    with (
        patch.object(class_tally, "load_parameters", return_value=parameters),
        use_portal_root(tmp_path),
        patch.object(portal, "_ducklake_write", return_value={"key": "rec-950"}) as write,
        patch("scripts.sync.ops.upsert_cache_row"),
    ):
        assert class_tally.tally(warehouse, NOW) == 0
    written = write.call_args[0][1]
    assert written["priority"] == "High" and written["source"] == "workflow-audit"


def test_a_late_or_failed_tally_exits_nonzero(capsys: pytest.CaptureFixture[str]) -> None:
    late = _Warehouse([_red("rec-1", 20, closed=19), _red("rec-2", 8)])
    assert late.tally() == 1 and len(late.recs) == 1
    assert "rec-2" in capsys.readouterr().err

    with patch("src.common.ducklake_reader_client.make_reader", side_effect=RuntimeError("reader down")):
        assert class_tally.main([]) == 1
    assert "reader down" in capsys.readouterr().err


@pytest.mark.parametrize("count", [99, 100, 101, 250])
def test_class_recs_are_read_past_a_full_page(count: int) -> None:
    warehouse = _Warehouse([])
    warehouse.recs = {f"rec-{i}": {"id": f"rec-{i}", "tags": ["t"], "status": "open"} for i in range(count)}
    assert sorted(r["id"] for r in class_tally.read_class_recs(warehouse, "t")) == sorted(warehouse.recs)


def test_a_short_read_of_class_recs_is_an_error_and_records_nothing() -> None:
    class _Cut(_Warehouse):
        """Announces one class rec more than it returns."""

        def named(self, verb: str, **params: str) -> list[dict]:
            page = super().named(verb, **params)
            return [{**r, "total": r["total"] + 1} for r in page] if verb == "recs_by_tag" else page

    warehouse = _Cut(_returning())
    warehouse.recs = {
        f"rec-{i}": {"id": f"rec-{i}", "tags": [class_tally.class_tag(KEY)], "status": "closed"} for i in range(900, 1000)
    }
    with pytest.raises(RuntimeError, match="101 recs announced, only 100 returned"):
        warehouse.tally()
    assert warehouse.writes == []


def test_reconcile_exits(capsys: pytest.CaptureFixture[str]) -> None:
    since, until = NOW - timedelta(days=7), NOW
    unkeyed = _red("rec-3", 2, key=None, workflow_tier="CI")
    warehouse = _Warehouse([*_returning(), unkeyed])
    report, code = class_tally.reconcile(warehouse, since, until)
    assert (code, report["unaccounted"], report["returned"]) == (1, 1, ["rec-2"])
    assert report["unkeyed"] == [{"id": "rec-3", "reason": "ci_tier_no_failing_check_or_older_commit"}]

    warehouse.tally()
    report, code = class_tally.reconcile(warehouse, since, until)
    assert (code, report["reds"], report["keyed"], report["recorded"]) == (0, 2, 1, ["rec-2"])

    (first,) = warehouse.recs.values()
    warehouse.recs["rec-999"] = {**first, "id": "rec-999"}
    assert class_tally.reconcile(warehouse, since, until)[1] == 1

    with patch("src.common.ducklake_reader_client.make_reader", return_value=_Warehouse([])):
        assert class_tally.main(["--reconcile", "--since", _ago(7), "--until", _ago(0)]) == 2
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["reds"] == 0
    with pytest.raises(SystemExit):
        class_tally.main(["--reconcile"])


_NAMES_NO_CHECK = (
    "pytest",
    "pytest_collection_error",
    "pytest_vacuous",
    "import_error",
    "yaml_parse_error",
    "terraform_error",
    "assertion_error",
    "mass_failure",
    "Validate fast tier (ruff lint, ruff format, mypy, prompt checks)",
    "Validate full tier (ruff, mypy, pytest, DQ runner, verifier harness)",
)
_NAMES_A_CHECK = (
    "arrival_missing",
    "arrival_unreadable",
    "convergence_refused",
    "convergence_read_error",
    "subagent_starved",
    "Terraform validate + fmt (both roots via validate.py)",
)


@pytest.mark.parametrize(
    "bundle,expected",
    [
        ({"failed_check": "tests/a/test_b.py::TestC::test_d"}, "tests/a/test_b.py"),
        ({"failed_check": "tests/a/test_b.py"}, "tests/a/test_b.py"),
        ({"failed_check": "tests/a/test_b/TestC.py::test_d"}, "tests/a/test_b.py"),
        ({"failed_check": "tests/a/test_b/OuterCase/TestC.py::test_d"}, "tests/a/test_b.py"),
        ({"failed_check": "validate_sloc_limits"}, "validate_sloc_limits"),
        ({"failed_check": "terraform::plan"}, "terraform::plan"),
        ({"failed_check": "unknown", "workflow_name": "Deploy", "workflow_to_tier_resolution": "unknown"}, "Deploy"),
        ({"failed_check": "pytest", "workflow_name": "CI", "workflow_to_tier_resolution": "CI"}, None),
        ({"failed_check": "evidence_insufficient_refusal", "workflow_name": "Apply"}, "Apply"),
        ({"workflow_name": "Apply"}, "Apply"),
        ({}, None),
        *[({"failed_check": c, "workflow_name": "CI", "workflow_to_tier_resolution": "CI"}, None) for c in _NAMES_NO_CHECK],
        *[({"failed_check": c, "workflow_name": "CI", "workflow_to_tier_resolution": "CI"}, c) for c in _NAMES_A_CHECK],
    ],
)
def test_class_key_is_the_failing_check_alone(bundle: dict, expected: str | None) -> None:
    assert class_key(bundle) == expected
    taxonomy = load_taxonomy()
    labels = {*taxonomy["step_name_to_category"], *(e["check_name"] for e in taxonomy["log_pattern_to_category"])}
    assert not labels - {*_NAMES_NO_CHECK, *_NAMES_A_CHECK}, "class each new taxonomy label as naming a check or not"


@pytest.mark.parametrize("check", _NAMES_NO_CHECK)
def test_a_step_name_or_generic_label_names_no_check(check: str) -> None:
    assert class_key({"failed_check": check, "workflow_to_tier_resolution": "CI", "workflow_name": "CI"}) is None
    assert class_key({"failed_check": check, "workflow_name": "Apply"}) == "Apply"


def test_two_classes_of_one_file_share_a_key_from_a_junit_report(tmp_path: Path) -> None:
    case = '<testcase classname="tests.a.test_b.{}" name="test_d"><failure type="E" message="{}"/></testcase>'
    report = tmp_path / "junit.xml"
    report.write_text(f"<testsuite>{case.format('TestC', 'one')}{case.format('TestE', 'two')}</testsuite>", encoding="utf-8")
    checks = [nodeids[0] for _, nodeids in error_signature_from_junit(report)]
    assert len(checks) == 2
    assert {class_key({"failed_check": c}) for c in checks} == {"tests/a/test_b.py"}


def test_class_tag_matches_the_tags_contract() -> None:
    doc = yaml.safe_load((ROOT / "docs/contracts/ops_recommendations.yaml").read_text(encoding="utf-8"))
    pattern = re.search(r"\^\[a-z\]\[a-z0-9-\]\*\$", doc["fields"]["tags"]["semantics"])
    assert pattern
    keys = ["tests/a/test_b.py", "tests/a/test_c.py", "Deploy Lambdas", "terraform::plan"]
    tags = [class_tally.class_tag(k) for k in keys]
    assert all(re.match(pattern.group(0), t) for t in tags)
    assert len(set(tags)) == len(keys)
    assert class_tally.class_tag(keys[0]) == tags[0]


@pytest.mark.parametrize("has_bundle", [True, False])
def test_class_key_is_stamped_from_the_bundle(tmp_path: Path, has_bundle: bool) -> None:
    data = {"failed_check": "tests/a/test_b.py::test_c"}
    canonical = {"sort_keys": True, "separators": (",", ":"), "ensure_ascii": True}
    sha = hashlib.sha256(json.dumps(data, **canonical).encode("ascii")).hexdigest()
    pending = tmp_path / "logs" / ".ci-rca-evidence-pending"
    pending.mkdir(parents=True)
    if has_bundle:
        (pending / f"{sha}.json").write_text(json.dumps({**data, "sha256": sha}), encoding="utf-8")
    ctx = {"evidence_bundle_ref": {"sha256": sha, "s3_uri": "", "upload_status": "upload_failed"}}
    with use_portal_root(tmp_path):
        _run_ci_rca_cross_check(ctx)
    assert ctx.get("class_key") == ("tests/a/test_b.py" if has_bundle else None)
    assert "class_key" in _PORTAL_OWNED_KEYS


@pytest.mark.parametrize("ref", [None, {"sha256": "c" * 64, "s3_uri": "", "upload_status": "upload_failed"}])
def test_a_callers_class_key_is_dropped(tmp_path: Path, ref: dict | None) -> None:
    import scripts.ops_data_portal as portal
    from tests.fixtures.ops_portal_records import VALID_FIELDS

    ctx: dict = {"class_key": "forged", "rca_confidence": "undetermined"}
    if ref:
        ctx["evidence_bundle_ref"] = ref
    with (
        use_portal_root(tmp_path),
        patch.object(portal, "get_ci_rca_strict_mode", return_value="warn"),
        patch.object(portal, "_ducklake_write", return_value={"key": "rec-950"}) as write,
        patch("scripts.sync.ops.upsert_cache_row"),
    ):
        portal.file_rec({**VALID_FIELDS, "source": "ci_rca"}, context_v2_json=ctx)
    assert "class_key" not in json.loads(write.call_args[0][1]["context_v2_json"])


def test_class_key_is_a_declared_portal_field() -> None:
    lifecycle = yaml.safe_load((ROOT / "docs/contracts/ci-rca-lifecycle.yaml").read_text(encoding="utf-8"))
    assert lifecycle["projection_fields"]["class_key"]["authored_by"].startswith("portal")


def test_tally_step_follows_the_filing_steps() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci-rca.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["rca"]["steps"]
    order = [s.get("id") for s in steps]
    assert order.index("class_tally") > order.index("mark_rca") > order.index("fallback")
    step = steps[order.index("class_tally")]
    assert step["run"].strip() == "bin/venv-python -m scripts.ci_rca.class_tally"
    assert "!cancelled()" in step["if"] and "hashFiles('scripts/ci_rca/class_tally.py') != ''" in step["if"]


@pytest.mark.parametrize("preventive", [{"window_days": 90, "threshold": 1}, {"window_days": True, "threshold": 2}])
def test_unusable_policy_values_raise(tmp_path: Path, preventive: dict) -> None:
    policy = tmp_path / "policy.yaml"
    policy.write_text(yaml.safe_dump({"recovery_policy": {"preventive": preventive}}), encoding="utf-8")
    with patch.object(class_tally, "contract", return_value=policy), pytest.raises(ValueError, match="threshold"):
        class_tally.load_parameters()


def test_an_incomplete_read_raises() -> None:
    warehouse = _Warehouse([_red("rec-1", 20, closed=19), _red("rec-2", 3)])
    warehouse.reds[0]["history"] = []
    with pytest.raises(RuntimeError, match="no version"):
        warehouse.tally()

    class _Short(_Warehouse):
        def named(self, verb: str, **params: str) -> list[dict]:
            return [{"id": "rec-5", "total": 1}] if verb == "recs_by_tag" else []

    with pytest.raises(RuntimeError, match="rec-5"):
        class_tally.read_class_recs(_Short([]), "t")


@pytest.mark.parametrize(
    "extra,reason",
    [({"evidence_bundle_ref": None}, "no_bundle"), ({"workflow_tier": "unknown"}, "other")],
)
def test_reconcile_names_why_a_red_is_unkeyed(extra: dict, reason: str) -> None:
    warehouse = _Warehouse([_red("rec-1", 2, key=None, **extra), {**_red("rec-2", 2, key=None), "context_v2_json": None}])
    report, code = class_tally.reconcile(warehouse, NOW - timedelta(days=7), NOW)
    assert code == 0
    assert report["unkeyed"] == [{"id": "rec-1", "reason": reason}, {"id": "rec-2", "reason": "no_bundle"}]
# timing trial, never merged
