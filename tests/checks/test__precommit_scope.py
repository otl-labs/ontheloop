"""Tests of scripts.checks._precommit_scope (rec-5768): the --pre pre-commit target derivation."""

from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Any

import pytest

from scripts.checks import _precommit_scope as ps
from tests.fixtures.subprocess_stubs import _mock_completed

_CONFIG = "repos:\n- repo: r\n  hooks:\n  - id: detect-secrets\n    args: ['--baseline', '.secrets.baseline']\n"
_BL = ".secrets.baseline"


def _baseline(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "version": "1",
        "plugins_used": [{"name": "A"}],
        "filters_used": [{"path": "detect_secrets.filters.x"}],
        "results": {"a.py": [{"type": "t", "line_number": 1}]},
        "generated_at": "t0",
    }
    data.update(over)
    return data


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("scripts.checks._common.ROOT", tmp_path)

    def setup(base: Any, head: Any, config: str | None = _CONFIG):
        outs = []
        outs.append(_mock_completed(0, stdout=config) if config is not None else _mock_completed(1))
        if isinstance(base, str) or base is None:
            outs.append(_mock_completed(1) if base is None else _mock_completed(0, stdout=base))
        else:
            outs.append(_mock_completed(0, stdout=json.dumps(base)))
        if head is not None:
            (tmp_path / _BL).write_text(head if isinstance(head, str) else json.dumps(head), encoding="utf-8")
        calls = iter(outs)
        monkeypatch.setattr("scripts.checks._common.run", lambda *a, **k: next(calls))
        return tmp_path

    return setup


class TestChangedAndAllModes:
    def test_diff_without_global_input_is_changed(self, tree) -> None:
        tree(None, None)
        scope = ps.derive_scope(["scripts/x.py"], "origin/main")
        assert (scope.mode, scope.files) == ("changed", ("scripts/x.py",))

    def test_config_in_diff_is_all(self, tree) -> None:
        tree(None, None)
        assert ps.derive_scope([".pre-commit-config.yaml"], "origin/main").mode == "all"

    def test_unreadable_config_is_all(self, tree) -> None:
        tree(None, None, config=None)
        assert ps.derive_scope(["scripts/x.py"], "origin/main").mode == "all"

    def test_unparseable_config_is_all(self, tree) -> None:
        tree(None, None, config="not: valid: yaml: [")
        assert ps.derive_scope(["scripts/x.py"], "origin/main").mode == "all"

    def test_non_dict_config_is_all(self, tree) -> None:
        tree(None, None, config="- a\n- b\n")
        assert ps.derive_scope(["scripts/x.py"], "origin/main").mode == "all"


class TestTargetedMode:
    def test_line_only_change_is_targeted_with_changed_file(self, tree) -> None:
        tree(_baseline(), _baseline(results={"a.py": [{"type": "t", "line_number": 2}]}, generated_at="t1"))
        scope = ps.derive_scope([_BL, "a.py"], "origin/main")
        assert scope.mode == "targeted"
        assert scope.files == (_BL, "a.py")
        assert scope.entries_changed == 1

    def test_removed_entry_for_file_outside_diff_is_added(self, tree) -> None:
        root = tree(_baseline(), _baseline(results={}))
        (root / "a.py").write_text("x", encoding="utf-8")
        scope = ps.derive_scope([_BL], "origin/main")
        assert scope.mode == "targeted" and "a.py" in scope.files

    def test_added_entry_is_added(self, tree) -> None:
        root = tree(_baseline(), _baseline(results={"a.py": [{"type": "t", "line_number": 1}], "b.py": [{"type": "t"}]}))
        (root / "b.py").write_text("x", encoding="utf-8")
        assert ps.derive_scope([_BL], "origin/main").files == (_BL, "b.py")

    def test_is_verified_flip_is_added(self, tree) -> None:
        root = tree(_baseline(), _baseline(results={"a.py": [{"type": "t", "line_number": 1, "is_verified": True}]}))
        (root / "a.py").write_text("x", encoding="utf-8")
        assert "a.py" in ps.derive_scope([_BL], "origin/main").files

    def test_generated_at_only_change_has_no_extras(self, tree) -> None:
        tree(_baseline(), _baseline(generated_at="t9"))
        scope = ps.derive_scope([_BL], "origin/main")
        assert (scope.mode, scope.files, scope.entries_changed) == ("targeted", (_BL,), 0)

    def test_entry_order_only_change_has_no_extras(self, tree) -> None:
        a, b = {"type": "t", "line_number": 1}, {"type": "u", "line_number": 2}
        tree(_baseline(results={"a.py": [a, b]}), _baseline(results={"a.py": [b, a]}))
        assert ps.derive_scope([_BL], "origin/main").files == (_BL,)

    def test_extra_for_file_absent_from_tree_is_dropped(self, tree) -> None:
        tree(_baseline(), _baseline(results={}))
        assert ps.derive_scope([_BL], "origin/main").files == (_BL,)

    def test_unsafe_extra_names_are_dropped(self, tree) -> None:
        tree(_baseline(results={"/etc/passwd": [{"type": "t"}], "../x": [{"type": "t"}]}), _baseline(results={}))
        assert ps.derive_scope([_BL], "origin/main").files == (_BL,)

    def test_absent_plugins_and_filters_on_both_sides_is_targeted(self, tree) -> None:
        bare = {"version": "1", "results": {}}
        tree(bare, bare)
        assert ps.derive_scope([_BL], "origin/main").mode == "targeted"


class TestFailClosed:
    def _mode(self, tree, base, head) -> str:
        tree(base, head)
        return ps.derive_scope([_BL], "origin/main").mode

    def test_unreadable_base_baseline(self, tree) -> None:
        assert self._mode(tree, None, _baseline()) == "all"

    def test_unreadable_head_baseline(self, tree) -> None:
        assert self._mode(tree, _baseline(), None) == "all"

    def test_non_json_base(self, tree) -> None:
        assert self._mode(tree, "nope", _baseline()) == "all"

    def test_non_json_head(self, tree) -> None:
        assert self._mode(tree, _baseline(), "nope") == "all"

    def test_non_dict_top_level(self, tree) -> None:
        assert self._mode(tree, _baseline(), "[1]") == "all"

    def test_non_dict_results(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(results=[])) == "all"

    def test_results_value_not_list(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(results={"a.py": "x"})) == "all"

    def test_results_element_not_dict(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(results={"a.py": ["x"]})) == "all"

    def test_version_change(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(version="2")) == "all"

    def test_unknown_new_key(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(extra=1)) == "all"

    def test_plugins_change(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(plugins_used=[{"name": "B"}])) == "all"

    def test_filters_change(self, tree) -> None:
        assert self._mode(tree, _baseline(), _baseline(filters_used=[])) == "all"

    def test_plugin_path(self, tree) -> None:
        same = _baseline(plugins_used=[{"name": "A", "path": "file:///p.py"}])
        assert self._mode(tree, same, same) == "all"

    def test_file_filter(self, tree) -> None:
        same = _baseline(filters_used=[{"path": "file://f.py"}])
        assert self._mode(tree, same, same) == "all"

    @pytest.mark.parametrize("key", ["file_hash", "file_name", "model"])
    def test_out_of_band_entry_key(self, tree, key: str) -> None:
        same = _baseline(plugins_used=[{"name": "A", key: "v"}])
        assert self._mode(tree, same, same) == "all"

    def test_non_list_plugins(self, tree) -> None:
        same = _baseline(plugins_used="x")
        assert self._mode(tree, same, same) == "all"

    def test_non_dict_element(self, tree) -> None:
        same = _baseline(filters_used=["x"])
        assert self._mode(tree, same, same) == "all"

    def test_non_string_path(self, tree) -> None:
        same = _baseline(filters_used=[{"path": 3}])
        assert self._mode(tree, same, same) == "all"


class TestMain:
    def test_main_prints_mode_and_files(self, tree, capsys: pytest.CaptureFixture) -> None:
        tree(None, None)
        assert ps.main(["--base", "HEAD", "scripts/x.py"]) == 0
        assert capsys.readouterr().out.splitlines() == ["mode=changed extra=0", "scripts/x.py"]

    def test_main_guard_runs_main(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("sys.argv", ["x", "--base", "HEAD"])
        monkeypatch.setattr("scripts.checks._common.run", lambda *a, **k: _mock_completed(1))
        with pytest.raises(SystemExit) as exc:
            runpy.run_module("scripts.checks._precommit_scope", run_name="__main__")
        assert exc.value.code == 0
