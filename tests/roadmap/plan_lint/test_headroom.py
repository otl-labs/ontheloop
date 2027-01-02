"""headroom's YAML reads go through the shared libyaml loader (rec-5372)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.roadmap import plan_lint
from scripts.roadmap.plan_lint import headroom
from tests.fixtures import plan_lint_fixtures as fx


class TestHeadroomLoader:
    def test_unbuilt_scan_parses_through_fast_loader(self, tmp_path: Path) -> None:
        plans = tmp_path / "docs" / "plans"
        plans.mkdir(parents=True)
        (plans / "PLAN-other.yaml").write_text("schema_version: 6\nscope:\n  - file: scripts/a.py\n", encoding="utf-8")
        ctx = SimpleNamespace(root=tmp_path, plan={"slug": "mine"}, scope=[{"file": "scripts/a.py"}], data_only=False)
        with (
            patch.object(headroom, "_recent_plan_paths", return_value=["docs/plans/PLAN-other.yaml"]),
            patch.object(headroom, "parse_yaml", wraps=headroom.parse_yaml) as spy,
        ):
            lines = headroom.unbuilt_same_file(ctx)
        assert spy.call_count == 1
        assert lines and "also scopes scripts/a.py" in lines[0]

    def test_malformed_yaml_still_reads_as_none(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("{bad: [unclosed", encoding="utf-8")
        assert headroom._load(bad) is None


def _plan(root: Path, name: str, files: list[str], **extra: object) -> None:
    fx.write_yaml(
        root,
        f"docs/plans/PLAN-{name}.yaml",
        {
            "schema_version": 7,
            "slug": name,
            "bundled_recommendations": ["rec-1"],
            "scope": [{"file": f, "action": "Modify", "purpose": "p"} for f in files],
            **extra,
        },
    )


class TestUnbuiltDataOnly:
    def test_data_only_lists_unbuilt_plans_from_files_alone(self, tmp_path: Path) -> None:
        head, main = tmp_path / "head", tmp_path / "main"
        fx.write_contract(main)
        for name in ("common-1", "common-2"):
            _plan(main, name, ["docs/shared.md"])
        _plan(main, "rare", ["scripts/a.py", "docs/shared.md"])
        _plan(main, "elsewhere", ["scripts/z.py"])
        _plan(main, "orphan", ["scripts/z.py"], bundled_recommendations=[], phase="T1.1")
        _plan(main, "rec-in-phase", ["scripts/z.py"], bundled_recommendations=[], phase="ad_hoc_rec: rec-2")
        _plan(main, "done", ["scripts/a.py"], implementation_declared=True)
        _plan(main, "report", ["scripts/a.py"], plan_type="REPORT-ONLY")
        _plan(main, "before-the-floor", ["scripts/a.py"], schema_version=6)
        _plan(main, "fixture", ["scripts/a.py"])
        _plan(head, "only-on-the-head", ["scripts/a.py"])
        plan = fx.make_plan(
            ("scripts/a.py", "Modify", "p"), ("docs/shared.md", "Modify", "p"), plan_path="docs/plans/PLAN-fixture.yaml"
        )
        contract = main / "docs" / "contracts" / "plan-obligations.yaml"
        with patch("subprocess.run", side_effect=AssertionError("a data-only run starts no process")):
            result = plan_lint.derive(plan, head, report=True, contract_path=contract, rules_root=main, data_only=True)
        assert [x for x in result.advisory if "unbuilt" in x] == [
            "docs/plans/PLAN-rare.yaml (unbuilt) also scopes scripts/a.py, docs/shared.md; whichever builds second rebases",
            "docs/plans/PLAN-common-1.yaml (unbuilt) also scopes docs/shared.md; whichever builds second rebases",
            "docs/plans/PLAN-common-2.yaml (unbuilt) also scopes docs/shared.md; whichever builds second rebases",
            "other unbuilt plans, no shared file: elsewhere, orphan, rec-in-phase",
            "unbuilt plans that name no recommendation, so have no owner: orphan",
        ]

    def test_an_unreadable_plan_is_left_out_and_the_rest_are_listed(self, tmp_path: Path) -> None:
        _plan(tmp_path, "good", ["scripts/a.py"])
        fx.write(tmp_path, "docs/plans/PLAN-bad.yaml", "schema_version: 7\n{bad: [unclosed")
        fx.write(tmp_path, "docs/plans/PLAN-bytes.yaml", "schema_version: 7\nscope: [3, {file: 4}]\n")
        ctx = plan_lint.Ctx(
            {"slug": "mine"}, [{"file": "scripts/a.py"}], tmp_path, [], True, data_only=True, main_root=tmp_path
        )
        assert headroom.unbuilt_same_file(ctx) == [
            "docs/plans/PLAN-good.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases",
            "other unbuilt plans, no shared file: bytes",
            "unbuilt plans that name no recommendation, so have no owner: bytes",
        ]

    def test_the_git_window_run_orders_and_names_the_same_way(self, tmp_path: Path) -> None:
        _plan(tmp_path, "shares", ["scripts/a.py"])
        _plan(tmp_path, "orphan", ["scripts/z.py"], bundled_recommendations=[])
        ctx = plan_lint.Ctx({"slug": "mine"}, [{"file": "scripts/a.py"}], tmp_path, [], True)
        window = ["docs/plans/PLAN-orphan.yaml", "docs/plans/PLAN-shares.yaml"]
        with patch.object(headroom, "_recent_plan_paths", return_value=window):
            assert headroom.unbuilt_same_file(ctx) == [
                "docs/plans/PLAN-shares.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases",
                "other unbuilt plans, no shared file: orphan",
                "unbuilt plans that name no recommendation, so have no owner: orphan",
            ]

    def test_other_spellings_are_listed_and_damaged_files_never_stop_the_run(self, tmp_path: Path) -> None:
        scope = "scope:\n  - file: scripts/a.py\n"
        for name, body in {
            "bom": "\ufeffschema_version: 7\n" + scope,
            "quoted-key": '"schema_version": 7\n' + scope,
            "spaced-colon": "schema_version : 7\n" + scope,
            "scope-number": "schema_version: 7\nscope: 5\n",
        }.items():
            fx.write(tmp_path, f"docs/plans/PLAN-{name}.yaml", body)
        (tmp_path / "docs" / "plans" / "PLAN-not-utf8.yaml").write_bytes(b"schema_version: 7\nintent: \xff\n")
        ctx = plan_lint.Ctx(
            {"slug": "mine"}, [{"file": "scripts/a.py"}], tmp_path, [], True, data_only=True, main_root=tmp_path
        )
        assert headroom.unbuilt_same_file(ctx)[:4] == [
            "docs/plans/PLAN-bom.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases",
            "docs/plans/PLAN-quoted-key.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases",
            "docs/plans/PLAN-spaced-colon.yaml (unbuilt) also scopes scripts/a.py; whichever builds second rebases",
            "other unbuilt plans, no shared file: scope-number",
        ]
