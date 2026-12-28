"""Mirror test for scripts/checks/iam_tf/validate_github_settings_coverage.py (rec-6427)."""

from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

_PKG = "scripts.checks.iam_tf."
mod = importlib.import_module(_PKG + "validate_github_settings_coverage")
ROOT = Path(__file__).resolve().parents[3]
registry = mod.registry

_REPO_TF = """
resource "github_repository" "this" {
  name = "x" # trailing comment
  visibility = "public"
  /* block comment */
  security_and_analysis {
    secret_scanning { status = "enabled" }
  }
  lifecycle {
    ignore_changes = [
      description, # comment
      allow_merge_commit,
    ]
  }
}
resource "github_repository_collaborator" "agent" {
  repository = "x"
}
"""
_LOCK = 'provider "registry.terraform.io/integrations/github" {\n  version     = "6.12.1"\n}\n'
_GATE = """
GATE_TYPES = frozenset({"github_repository_collaborator"})
NON_GATE_TYPES = frozenset({"github_repository"})
RULESET = "github_repository_ruleset"
"""


def _row(**kw: Any) -> dict[str, Any]:
    return kw


def _good_rows() -> list[dict[str, Any]]:
    by_hand = {
        "scope": "repository",
        "state": "by_hand",
        "reason_class": "operator_choice",
        "reason": "r",
        "ui_path": "u",
        "verify": "v",
    }
    return [
        _row(id="repo", scope="repository", setting="github_repository", state="managed", address="github_repository.this"),
        _row(
            id="collab",
            scope="repository",
            setting="github_repository_collaborator",
            state="managed",
            address="github_repository_collaborator.agent",
        ),
        _row(
            id="vis",
            scope="repository",
            setting="github_repository.visibility",
            state="managed",
            address="github_repository.this.visibility",
        ),
        _row(id="desc", setting="github_repository.description", **by_hand),
        _row(id="amc", setting="github_repository.allow_merge_commit", **by_hand),
    ]


def _doc(rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"schema_version": 1, "rows": rows if rows is not None else _good_rows()}


def _findings(doc: Any = None, tf: str = _REPO_TF, lock: str | None = _LOCK, ids: set[str] | None = None) -> list[str]:
    return mod.coverage_findings(_doc() if doc is None else doc, {"repo.tf": tf}, lock, ids if ids is not None else {"a.b"})


def _has(findings: list[str], needle: str) -> bool:
    return any(needle in f for f in findings)


def _tree(tmp_path: Path, doc: Any = None, *, list_text: str | None = None) -> Path:
    for rel, text in (
        (mod.LOCK_PATH, _LOCK),
        (f"{mod.TF_DIR}/repo.tf", _REPO_TF),
        (mod.GATE_PATH, _GATE),
        (mod.PROJECT_CONFIG_PATH, yaml.safe_dump({"settings": [{"id": "a.b"}]})),
        (mod.LIST_PATH, list_text if list_text is not None else yaml.safe_dump(_doc() if doc is None else doc)),
    ):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_every_terraform_github_type_and_ignored_attribute_is_listed() -> None:
    failed: list[str] = []
    findings, examined = mod.tree_findings(ROOT)
    assert findings == []
    assert examined > 0
    mod.validate_github_settings_coverage(failed)
    assert failed == []

    doc = yaml.safe_load((ROOT / mod.LIST_PATH).read_text(encoding="utf-8"))
    tf = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / mod.TF_DIR).glob("*.tf")}
    lock = (ROOT / mod.LOCK_PATH).read_text(encoding="utf-8")
    without_managed = copy.deepcopy(doc)
    without_managed["rows"] = [r for r in doc["rows"] if r.get("address") != "github_repository_collaborator.agent"]
    assert _has(mod.coverage_findings(without_managed, tf, lock, None), "github_repository_collaborator.agent")
    without_ignored = copy.deepcopy(doc)
    without_ignored["rows"] = [r for r in doc["rows"] if r.get("setting") != "github_repository.description"]
    assert _has(mod.coverage_findings(without_ignored, tf, lock, None), "ignored attribute description")


def test_unhashable_row_fields_are_findings_not_raises() -> None:
    rows = _good_rows() + [
        _row(id=["x"], scope="repository", setting=["y"], state="managed", address={"z": 1}),
        _row(
            id="u1",
            scope="repository",
            setting={"a": 1},
            state="by_hand",
            reason_class="operator_choice",
            reason="r",
            ui_path="u",
            verify="v",
        ),
    ]
    findings = _findings(_doc(rows))
    assert _has(findings, "id missing or not a string")
    assert _has(findings, "setting missing")


def test_good_synthetic_tree_has_no_findings() -> None:
    assert _findings() == []


def test_lock_without_provider_version() -> None:
    assert _has(_findings(lock="provider {}"), "no integrations/github version")


def test_unlisted_address() -> None:
    rows = [r for r in _good_rows() if r["id"] != "collab"]
    assert _has(_findings(_doc(rows)), "github_repository_collaborator.agent: declared under")


def test_unlisted_ignored_attribute() -> None:
    rows = [r for r in _good_rows() if r["id"] != "amc"]
    assert _has(_findings(_doc(rows)), "ignored attribute allow_merge_commit")


def test_managed_address_absent_from_hcl() -> None:
    rows = _good_rows() + [_row(id="ghost", scope="repository", setting="github_x", state="managed", address="github_x.y")]
    assert _has(_findings(_doc(rows)), "github_x.y is not declared")


def test_managed_attribute_not_set_and_ignored() -> None:
    rows = _good_rows()
    rows.append(_row(id="n", scope="repository", setting="s", state="managed", address="github_repository.this.homepage_url"))
    rows.append(_row(id="i", scope="repository", setting="s", state="managed", address="github_repository.this.description"))
    tf = _REPO_TF.replace('visibility = "public"', 'visibility = "public"\n  description = "d"')
    findings = _findings(_doc(rows), tf=tf)
    assert _has(findings, "homepage_url is not set in the HCL")
    assert _has(findings, "description is in ignore_changes")


def test_duplicate_id_and_bad_row_shapes() -> None:
    rows = _good_rows() + [_good_rows()[0], "x", _row(scope="repository", state="not_used", setting="s")]
    findings = _findings(_doc(rows))
    assert _has(findings, "duplicate id")
    assert _has(findings, "row 6: not a mapping")
    assert _has(findings, "row 7: id missing")


def test_bad_state_scope_and_missing_setting() -> None:
    rows = _good_rows() + [
        _row(id="a1", scope="repository", setting="s", state="weird"),
        _row(id="a2", scope="planet", setting="", state="not_used"),
    ]
    findings = _findings(_doc(rows))
    assert _has(findings, "state 'weird'")
    assert _has(findings, "scope 'planet'")
    assert _has(findings, "setting missing")


def test_missing_per_state_key_and_extra_key() -> None:
    rows = _good_rows() + [
        _row(id="m1", scope="repository", setting="s", state="managed"),
        _row(id="m2", scope="repository", setting="s", state="managed", address="github_repository.this", apply_path="x"),
        _row(id="b1", scope="repository", setting="s", state="by_hand", address="github_repository.this"),
    ]
    findings = _findings(_doc(rows))
    assert _has(findings, "managed row lacks address")
    assert _has(findings, "key 'apply_path' is not allowed on a managed row")
    assert _has(findings, "key 'address' is not allowed on a by_hand row")
    assert _has(findings, "by_hand row lacks verify")


def test_by_hand_value_rules() -> None:
    base = {"scope": "repository", "state": "by_hand", "setting": "s", "ui_path": "u", "reason": "r"}
    rows = _good_rows() + [
        _row(id="v1", reason_class="operator_choice", verify=" ", **base),
        _row(id="v2", reason_class="bogus", verify="v", **base),
        _row(id="v3", reason_class="pending_move", verify="v", **base),
        _row(id="v4", reason_class="pending_move", verify="v", rec="rec-1", ref="no.such", **base),
    ]
    findings = _findings(_doc(rows))
    assert _has(findings, "verify must be a non-empty string")
    assert _has(findings, "reason_class 'bogus'")
    assert _has(findings, "v3': pending_move names no rec id")
    assert _has(findings, "ref 'no.such' is not a")
    assert not _has(findings, "v4': pending_move")


def test_ref_resolves_when_it_names_a_row() -> None:
    rows = _good_rows()
    rows[3]["ref"] = "a.b"
    assert _findings(_doc(rows)) == []


def test_ref_not_checked_without_the_config_registry() -> None:
    rows = _good_rows()
    rows[3]["ref"] = "anything"
    assert mod.coverage_findings(_doc(rows), {"repo.tf": _REPO_TF}, _LOCK, None) == []


def test_ignore_changes_all_and_expression() -> None:
    all_tf = _REPO_TF.replace(
        "ignore_changes = [\n      description, # comment\n      allow_merge_commit,\n    ]", "ignore_changes = all"
    )
    assert _has(_findings(tf=all_tf), "ignore_changes is not a bare attribute list ('all')")
    expr_tf = _REPO_TF.replace("allow_merge_commit,", 'tags["x"],')
    assert _has(_findings(tf=expr_tf), "is not a bare attribute name")
    unterminated = 'resource "github_repository" "this" {\n  lifecycle {\n    ignore_changes = [ description\n'
    assert _has(_findings(tf=unterminated), "github_repository.this")


def test_malformed_list_file() -> None:
    assert _has(_findings(doc=["x"]), "not a mapping with a rows list")
    assert _has(_findings(doc={"rows": "x"}), "not a mapping with a rows list")


def test_module_data_and_count_blocks_are_findings() -> None:
    tf = (
        _REPO_TF
        + '\nmodule "m" {}\ndata "github_user" "u" {}\nresource "github_repository_environment" "e" {\n  count = 2\n}\n'
    )
    findings = _findings(tf=tf)
    assert _has(findings, "module block 'm'")
    assert _has(findings, "data block 'github_user'")
    assert _has(findings, "count or for_each")


def test_strings_with_comment_markers_and_escapes_survive() -> None:
    tf = 'resource "github_repository" "this" {\n  name = "a#b//c \\" d"\n  visibility = "public"\n}\n'
    out = mod.declared({"x.tf": tf}, [])
    assert {"name", "visibility"} <= out["github_repository.this"][0]
    unterminated = mod._block_end('a { "str \\" }', 2)
    assert unterminated == len('a { "str \\" }')
    assert mod._strip_comments("a /* never closed") == "a "


def test_gate_constants_and_apply_path() -> None:
    constants = mod._gate_constants(_GATE)
    assert constants is not None
    assert mod.apply_path("github_repository_ruleset", constants) == "operator admin tier (refused in CI)"
    assert mod.apply_path("github_repository_collaborator", constants) == "CI apply once the operator names it in gate_change"
    assert mod.apply_path("github_repository", constants) == "CI apply"
    assert mod.apply_path("github_other", constants) is None
    assert mod.apply_path("github_repository", None) is None
    assert mod._gate_constants("def (") is None
    assert mod._gate_constants("GATE_TYPES = frozenset()") is None


class TestLookup:
    def test_managed_row_prints_derived_apply_path(self, tmp_path: Path) -> None:
        out = mod.lookup(_tree(tmp_path), "collaborator")
        assert "  applies: CI apply once the operator names it in gate_change" in out
        assert "  address: github_repository_collaborator.agent" in out

    def test_by_hand_row_prints_ui_path(self, tmp_path: Path) -> None:
        out = mod.lookup(_tree(tmp_path), "description")
        assert "  ui_path: u" in out
        assert "  verify: v" in out

    def test_no_match(self, tmp_path: Path) -> None:
        assert mod.lookup(_tree(tmp_path), "zzz") == ["no row matches 'zzz'"]

    def test_unparseable_gate_prints_no_apply_path(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        (root / mod.GATE_PATH).write_text("def (", encoding="utf-8")
        assert not any("applies:" in line for line in mod.lookup(root, "collaborator"))

    def test_unreadable_gate_script_is_printed(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        (root / mod.GATE_PATH).unlink()
        assert any("terraform_github_apply_gate.py: unreadable" in line for line in mod.lookup(root, "collaborator"))

    def test_missing_gate_and_bad_list(self, tmp_path: Path) -> None:
        root = _tree(tmp_path, doc={"rows": [_good_rows()[1], "skip"]})
        (root / mod.GATE_PATH).unlink()
        assert not any("applies:" in line for line in mod.lookup(root, "collaborator"))
        root2 = _tree(tmp_path / "b", doc=["x"])
        assert mod.lookup(root2, "x") == [f"{mod.LIST_PATH}: not a mapping with a rows list"]


class TestTreeFindings:
    def test_missing_list_file(self, tmp_path: Path) -> None:
        assert mod.tree_findings(tmp_path) == ([f"{mod.LIST_PATH}: missing"], 0)

    def test_not_yaml_list_file(self, tmp_path: Path) -> None:
        findings, examined = mod.tree_findings(_tree(tmp_path, list_text="a: [unclosed"))
        assert _has(findings, "unreadable (ParserError)")
        assert examined == 0

    def test_unreadable_inputs_are_findings(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        (root / mod.LOCK_PATH).unlink()
        (root / mod.PROJECT_CONFIG_PATH).unlink()
        (root / mod.TF_DIR / "bad.tf").write_bytes(b"\xff\xfe")
        findings, _ = mod.tree_findings(root)
        assert _has(findings, ".terraform.lock.hcl: unreadable")
        assert _has(findings, "bad.tf: unreadable")
        assert _has(findings, "project-configuration.yaml: unreadable")
        assert _has(findings, "no settings list")

    def test_empty_list_file_is_a_finding(self, tmp_path: Path) -> None:
        findings, _ = mod.tree_findings(_tree(tmp_path, list_text="# only a comment\n"))
        assert _has(findings, "not a mapping with a rows list")

    def test_non_mapping_list_counts_zero_rows(self, tmp_path: Path) -> None:
        findings, examined = mod.tree_findings(_tree(tmp_path, doc=["x"]))
        assert _has(findings, "not a mapping with a rows list")
        assert examined == 0

    def test_validate_declares_examined_and_fails_on_findings(self) -> None:
        registry.pop_declaration()
        failed: list[str] = []
        with patch.object(mod, "tree_findings", return_value=([], 5)):
            mod.validate_github_settings_coverage(failed)
        declaration = registry.pop_declaration()
        assert failed == []
        assert declaration is not None
        assert declaration.kind == "examined"
        assert declaration.count == 5
        with patch.object(mod, "tree_findings", return_value=(["boom"], 1)):
            mod.validate_github_settings_coverage(failed)
        assert failed == ["GitHub settings coverage"]


def _schema(tmp_path: Path) -> Path:
    block = {"attributes": {"name": {"required": True}, "description": {"optional": True}, "id": {"computed": True}}}
    block["block_types"] = {"pages": {}}
    schema = {
        "provider_schemas": {
            "p": {
                "resource_schemas": {
                    "github_repository": {"block": block},
                    "github_repository_collaborator": {"block": {"attributes": {"repository": {}}}},
                    "github_team": {"block": {"attributes": {}}},
                    "github_repository_ruleset": {"block": {"attributes": {}, "block_types": {"rules": {"modelled_key": 1}}}},
                }
            }
        }
    }
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    return path


class TestSurvey:
    def test_missing_and_unknown(self, tmp_path: Path) -> None:
        rows = [
            _row(id="t1", scope="repository", setting="github_repository", state="not_used"),
            _row(id="t2", scope="repository", setting="github_gone", state="not_used"),
            _row(id="a1", scope="repository", setting="github_repository.name", state="not_used"),
            _row(id="a2", scope="repository", setting="github_repository.removed", state="not_used"),
            _row(id="k1", scope="repository", setting="github_repository_ruleset.modelled_key", state="not_used"),
            _row(id="k2", scope="repository", setting="github_repository_ruleset.unmodelled", state="not_used"),
        ]
        root = _tree(tmp_path / "t", doc=_doc(rows))
        missing, unknown = mod.survey(root, _schema(tmp_path).read_text())
        assert missing == ["type github_repository_collaborator", "github_repository.description", "github_repository.pages"]
        assert unknown == ["type github_gone", "github_repository.removed", "github_repository_ruleset.modelled_key"]

    def test_new_nested_option_of_a_managed_type_is_missing(self, tmp_path: Path) -> None:
        rows = [
            _row(id="r", scope="repository", setting="github_repository", state="not_used"),
            _row(id="p", scope="repository", setting="github_p", state="managed", address="github_p.this"),
        ]
        nested = {"attributes": {"known": {"optional": True}, "new": {"optional": True}, "seen": {"computed": True}}}
        types = {
            "github_repository": {"block": {}},
            "github_repository_ruleset": {"block": {}},
            "github_p": {"block": {"attributes": {"repository": {}}, "block_types": {"rules": {"block": nested}}}},
        }
        dump = json.dumps({"provider_schemas": {"p": {"resource_schemas": types}}})
        doc = _doc(rows) | {"known_options": {"github_p": ["rules", "rules.known", "rules.gone"]}}
        root = _tree(tmp_path / "t", doc=doc)
        assert mod.survey(root, dump) == (["github_p.rules.new"], ["github_p.rules.gone"])

    def test_findings_name_the_change_and_the_rows_that_wait_on_the_provider(self, tmp_path: Path) -> None:
        waiting = {"scope": "organization", "state": "by_hand", "reason": "r", "ui_path": "u", "verify": "v"}
        rows = _good_rows() + [
            _row(id="w1", setting="s", reason_class="provider_gap", **waiting),
            _row(id="w2", setting="s", reason_class="pending_move", rec="rec-1", **waiting),
        ]
        findings = mod.survey_findings(_tree(tmp_path / "t", doc=_doc(rows)), _schema(tmp_path).read_text())
        assert "new in this provider version: github_repository.pages" in findings
        assert _has(findings, "no longer as")
        assert findings[-1].endswith("wait on the provider: w1, w2.")

    def test_main_modes(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        root = _tree(tmp_path / "t")
        assert mod.main(["--lookup", "collaborator"], root) == 0
        assert mod.main(["--survey", str(_schema(tmp_path))], root) == 1
        assert mod.main([], root) == 0
        (root / mod.LOCK_PATH).write_text("provider {}", encoding="utf-8")
        assert mod.main([], root) == 1
        out = capsys.readouterr().out
        assert "new in this provider version: github_repository.pages" in out
        assert "address: github_repository_collaborator.agent" in out

    @pytest.mark.parametrize("argv", [["--surveys"], ["--survey", "a.json", "b.json"], ["--lookup"]])
    def test_an_argument_it_does_not_know_is_refused(self, argv: list[str], tmp_path: Path) -> None:
        assert mod.main(argv, _tree(tmp_path / "t")) == 2

    @pytest.mark.parametrize("returncode", [0, 1])
    def test_locked_schema_installs_offline_and_exits_with_a_failed_command_output(
        self, returncode: int, tmp_path: Path
    ) -> None:
        result = type("Result", (), {"returncode": returncode, "stdout": "{}", "stderr": " boom"})
        with patch.object(mod._common, "run", return_value=result) as run:
            if returncode:
                with pytest.raises(SystemExit, match="(?s)terraform init failed for integrations/github 1.2.3:.*boom"):
                    mod.locked_schema(tmp_path, "1.2.3")
            else:
                assert mod.locked_schema(tmp_path, "1.2.3") == "{}"
        init = run.call_args_list[0].args[0]
        assert init[-1] == f"-plugin-dir={tmp_path / mod.TF_DIR / '.terraform' / 'providers'}"

    def test_survey_clean_exit(self, tmp_path: Path) -> None:
        schema = {
            "provider_schemas": {
                "p": {
                    "resource_schemas": {
                        "github_repository": {"block": {"attributes": {"name": {"required": True}}}},
                        "github_repository_ruleset": {"block": {}},
                    }
                }
            }
        }
        path = tmp_path / "s.json"
        path.write_text(json.dumps(schema), encoding="utf-8")
        rows = [
            _row(id="t1", scope="repository", setting="github_repository", state="not_used"),
            _row(id="a1", scope="repository", setting="github_repository.name", state="not_used"),
        ]
        assert mod.main(["--survey", str(path)], _tree(tmp_path / "t", doc=_doc(rows))) == 0


def test_check_is_registered_in_the_fast_tier() -> None:
    manifest = importlib.import_module(_PKG + "_manifest")
    entry = next(e for e in manifest.ENTRIES if e.name == "validate_github_settings_coverage")
    assert entry.pre is True
    assert entry.full_segment == "full_after_lint"
    assert "docs/contracts/project-configuration.yaml" in entry.pre_globs
    assert "terraform/github/**" in entry.pre_globs
    assert registry.resolve("validate_github_settings_coverage") is mod.validate_github_settings_coverage
