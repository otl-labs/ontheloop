"""Mirror tests for scripts/checks/contracts/validate_project_configuration.py (Decision 224).

A fixture copies the real contract and its cross-reference inputs into a tmp root and touches
every path the rows name; each negative case mutates one field and asserts the check fails with
a finding that names the defect, modelled on tests/checks/contracts/test_validate_ports_contract.py.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts.validate_project_configuration import validate_project_configuration
from scripts.session.merge_checks import verdict_app_id

_REPO = Path(__file__).resolve().parents[3]
_CONTRACT = "docs/contracts/project-configuration.yaml"
_ROLES = "docs/contracts/path-roles.yaml"
_COPIED = (
    _CONTRACT,
    "docs/contracts/ports.yaml",
    "docs/contracts/path-roles.yaml",
    "docs/contracts/release-classification.yaml",
    "docs/contracts/executor-personas.yaml",
    "docs/contracts/inference-provider.yaml",
    "docs/contracts/decision-entry.yaml",
    "docs/ROADMAP-PLATFORM.yaml",
    "docs/ROADMAP-PLATFORM-ARCHIVE.yaml",
    "docs/DECISIONS.md",
    "docs/DECISIONS_ARCHIVE.md",
    "scripts/CLAUDE.md",
)
_TOUCHED = (
    ".github/actions/aws-region/action.yml",
    "terraform/bootstrap/CLAUDE.md",
    "terraform/github/CLAUDE.md",
    "src/common/config.py",
    "scripts/aws_profile.py",
    "src/common/ducklake_reader_client.py",
    "src/turn_capture/transcript.py",
    "scripts/telemetry_capture/runner.py",
    ".claude/settings.json",
    ".claude/hooks/merge_gate.py",
    "config/aws-region",
)


def _touch(root: Path, rel: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for rel in _COPIED:
        src = _REPO / rel
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, tmp_path / rel)
    for rel in _TOUCHED:
        _touch(tmp_path, rel)
    files = yaml.safe_load((_REPO / _CONTRACT).read_text(encoding="utf-8"))["files"]
    (tmp_path / files["project_file"]).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / files["project_file"]).write_text("schema_version: 1\n", encoding="utf-8")
    for row in yaml.safe_load((_REPO / _ROLES).read_text(encoding="utf-8"))["roles"].values():
        if row["path"].endswith("/"):
            (tmp_path / row["path"]).mkdir(parents=True, exist_ok=True)
        else:
            _touch(tmp_path, row["path"])
    return tmp_path


def _mutate(root: Path, fn: Callable[[dict[str, Any]], None]) -> None:
    path = root / _CONTRACT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _row(data: dict[str, Any], row_id: str) -> dict[str, Any]:
    return next(s for s in data["settings"] if s["id"] == row_id)


def _expect_failure(root: Path, capsys: pytest.CaptureFixture[str], needle: str) -> None:
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == ["Project configuration contract"]
    assert needle in capsys.readouterr().out


def test_real_contract_passes() -> None:
    failed: list[str] = []
    validate_project_configuration(failed)
    assert failed == []
    declaration = registry._CURRENT_DECLARATION
    settings = yaml.safe_load((_REPO / _CONTRACT).read_text(encoding="utf-8"))["settings"]
    assert declaration is not None and declaration.count == len(settings)


def test_missing_contract_file_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _expect_failure(tmp_path, capsys, "project-configuration.yaml")


def test_rejects_blank_basis(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.profile").update(basis=" "))
    _expect_failure(root, capsys, "basis is blank")


# (a) duplicate row ids
def test_rejects_duplicate_setting_ids(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["settings"].append(dict(d["settings"][0])))
    _expect_failure(root, capsys, "duplicate setting ids")


# (b) kind must be a key of kinds
def test_rejects_unknown_kind(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.profile").update(kind="exotic"))
    _expect_failure(root, capsys, "is not a key of kinds")


# (c) the defining rule: a secret or private row may never name a tracked or in-tree home.
def test_rejects_secret_row_in_tracked_home(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token")["homes"].update(local="project_file"))
    _expect_failure(root, capsys, "secret/private row names tracked/in-tree home")


def test_rejects_undeclared_home_in_kind_homes(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["kind_homes"]["machine"]["local"].append("nonexistent_home"))
    _expect_failure(root, capsys, "names undeclared home")


def test_rejects_kind_homes_secret_naming_tracked_home(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["kind_homes"]["secret"]["local"].append("clone_file"))
    _expect_failure(root, capsys, "kind_homes.secret.local names tracked/in-tree home")


def test_rejects_home_not_allowed_for_kind(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.profile")["homes"].update(local="project_file"))
    _expect_failure(root, capsys, "is not allowed for kind")


def test_rejects_row_home_not_a_declared_home(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.profile")["homes"].update(local="nonexistent_home"))
    _expect_failure(root, capsys, "is not a declared home")


def _add_vendor_store_without_citation(d: dict[str, Any]) -> None:
    _row(d, "ports.run_persona.litellm.api_key.primary")["homes"].update(local=["user_env_file", "vendor_store"])
    if "vendor_store" not in d["kind_homes"]["secret"]["local"]:
        d["kind_homes"]["secret"]["local"].append("vendor_store")


def test_rejects_vendor_store_home_without_decision_206_citation(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, _add_vendor_store_without_citation)
    _expect_failure(root, capsys, "needs 'Decision 206 clause 2' cited in basis")


# (d) applies_when shape and the declared port/adapter pair
def test_rejects_undeclared_port_adapter_pair(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root,
        lambda d: _row(d, "ports.run_persona.litellm.model").update(applies_when={"port": "run_persona", "adapter": "gemini"}),
    )
    _expect_failure(root, capsys, "does not name a declared port/adapter pair")


def test_rejects_malformed_applies_when(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(applies_when={"weird": "shape"}))
    _expect_failure(root, capsys, "is neither always, {port, adapter} nor {cloud}")


def test_rejects_undeclared_cloud_in_applies_when(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(applies_when={"cloud": "gcp"}, id="clouds.gcp.region"))
    _expect_failure(root, capsys, "applies_when cloud 'gcp' is not declared")


def test_rejects_port_adapter_id_on_always_row(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "ports.<port>.adapter").update(id="ports.foo.bar.adapter"))
    _expect_failure(root, capsys, "needs applies_when port/adapter, not always")


# (k) a row id must fit its applies_when
def test_rejects_id_applies_when_mismatch(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root,
        lambda d: _row(d, "ports.run_persona.litellm.model").update(
            applies_when={"port": "run_persona", "adapter": "claude_cli"}
        ),
    )
    _expect_failure(root, capsys, "id does not match its applies_when port/adapter")


def test_rejects_cloud_id_applies_when_mismatch(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(id="clouds.gcp.region"))
    _expect_failure(root, capsys, "id does not match its applies_when cloud")


# (e) variables and exports
def test_rejects_secret_row_with_null_variable(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token").update(variable=None))
    _expect_failure(root, capsys, "needs a non-null variable")


def test_rejects_secret_row_with_non_null_default(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token")["defaults"].update(local="x"))
    _expect_failure(root, capsys, "needs null defaults")


def test_rejects_project_row_with_malformed_override_variable(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(variable="region"))
    _expect_failure(root, capsys, "does not match")


def test_rejects_malformed_export(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(exports=["aws_region"]))
    _expect_failure(root, capsys, "export 'aws_region' does not match")


# (f) readers
def test_rejects_reader_that_does_not_resolve(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(readers=["nowhere/missing.py"]))
    _expect_failure(root, capsys, "is neither an existing path nor a resolvable owning item")


# (g) this_repository shape
def test_rejects_this_repository_owning_item_that_does_not_resolve(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region")["this_repository"].update(owning_item="T9.99:c1"))
    _expect_failure(root, capsys, "does not resolve")


def test_rejects_resolved_row_current_home_mismatch(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root,
        lambda d: _row(d, "clouds.aws.region")["this_repository"].update(status="resolved", current_home="wrong/path.yaml"),
    )
    _expect_failure(root, capsys, "does not match its local home")


def test_rejects_resolved_secret_row_with_non_null_current_home(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root,
        lambda d: _row(d, "ports.change_surface.github.token").update(
            this_repository={"current_home": "somewhere.yaml", "status": "resolved", "owning_item": "T4.24:c16"}
        ),
    )
    _expect_failure(root, capsys, "resolved secret/private row needs a null current_home")


def test_rejects_accepted_this_repository_without_dec_owner(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root,
        lambda d: _row(d, "ports.run_persona.litellm.model")["this_repository"].update(status="accepted", owning_item="T4.2"),
    )
    _expect_failure(root, capsys, "needs a dec-NNN owning_item")


def test_rejects_this_repository_null_current_home_without_note(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "ports.<port>.adapter")["this_repository"].update(note=None))
    _expect_failure(root, capsys, "current_home null needs a non-empty note")


# (h) enforcement
def test_rejects_unknown_enforcement(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.profile").update(enforcement="validate_nonexistent_check"))
    _expect_failure(root, capsys, "is neither 'advisory' nor a registered check")


# (i) semantics keys
def test_rejects_semantics_key_naming_no_field(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["semantics"].update(surprise_field="x"))
    _expect_failure(root, capsys, "'surprise_field' names no field")


# (j) ambient trigger
def test_rejects_ambient_trigger_without_contract_pointer(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    claude_md = root / "scripts/CLAUDE.md"
    claude_md.write_text(
        claude_md.read_text(encoding="utf-8").replace("docs/contracts/project-configuration.yaml", "docs/contracts/gone.yaml"),
        encoding="utf-8",
    )
    _expect_failure(root, capsys, "no longer names docs/contracts/project-configuration.yaml")


def test_rejects_unknown_top_level_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d.update(surprise=1))
    _expect_failure(root, capsys, "surprise")


def test_failing_contract_appends_check_label(root: Path) -> None:
    _mutate(root, lambda d: d.update(surprise=1))
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == ["Project configuration contract"]


def test_entry_resolves_and_is_sequenced() -> None:
    assert registry.resolve("validate_project_configuration") is validate_project_configuration
    assert "validate_project_configuration" in {s.name for s in registry.pre_sequence()}
    assert "validate_project_configuration" in {s.name for s in registry.full_sequence()}


# (l) gates.<persona>.verdict_source rows
def _gates_row(data: dict[str, Any], persona: str) -> dict[str, Any]:
    return _row(data, f"gates.{persona}.verdict_source")


def _seed_every_reader(root: Path) -> None:
    for row in yaml.safe_load((root / _CONTRACT).read_text(encoding="utf-8"))["settings"]:
        for reader in row["readers"]:
            if "/" in reader and not (root / reader).exists():
                _touch(root, reader)


def test_real_contract_passes_rule_l(root: Path) -> None:
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []


def test_role_table_finding_fails_the_check(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []
    path = root / _ROLES
    body = yaml.safe_load(path.read_text(encoding="utf-8"))
    names = list(body["roles"])
    names[-1], names[-2] = names[-2], names[-1]
    body["roles"] = {n: body["roles"][n] for n in names}
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")
    _expect_failure(root, capsys, "path-roles: roles are not sorted by name")


def test_rejects_missing_gates_row(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["settings"].remove(_gates_row(d, "plan_critic")))
    _expect_failure(root, capsys, "gates.plan_critic.verdict_source row is missing")


def test_rejects_extra_gates_row_for_a_non_verdict_persona(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def add(d: dict[str, Any]) -> None:
        extra = dict(_gates_row(d, "plan_critic"), id="gates.plan_agent.verdict_source")
        d["settings"].append(extra)

    _mutate(root, add)
    _expect_failure(root, capsys, "plan_agent, which is not a verdict persona")


def test_rejects_gates_row_with_a_variable(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _gates_row(d, "code_reviewer").update(variable="OTL_CODE_REVIEWER_SOURCE"))
    _expect_failure(root, capsys, "must be kind project with a null variable")


def test_rejects_gates_row_with_local_differing_from_cloud(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _gates_row(d, "code_reviewer").update(defaults={"local": "actions", "cloud": "in_session"}))
    _expect_failure(root, capsys, "defaults.local and defaults.cloud must be equal")


def test_rejects_gates_row_value_outside_the_enum(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _gates_row(d, "decision_scout").update(defaults={"local": "both", "cloud": "both"}))
    _expect_failure(root, capsys, "defaults must each be in_session or actions")


def _project_file(root: Path) -> Path:
    target = root / yaml.safe_load((root / _CONTRACT).read_text(encoding="utf-8"))["files"]["project_file"]
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def test_rejects_project_file_with_an_unread_gates_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project_file(root).write_text("gates:\n  plan_critic:\n    verdict_source: actions\n", encoding="utf-8")
    _expect_failure(root, capsys, "sets a gate no reader reads")


def test_rejects_unparseable_project_file(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = _project_file(root)
    target.write_text("gates: [unclosed\n", encoding="utf-8")
    _expect_failure(root, capsys, f"{target.relative_to(root).as_posix()} does not parse")


def test_project_file_without_a_gates_key_passes(root: Path) -> None:
    _project_file(root).write_text("schema_version: 1\nproject: {ref: demo}\n", encoding="utf-8")
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []


def test_rejects_unreadable_persona_registry(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / "docs/contracts/executor-personas.yaml").write_text("personas: [unclosed\n", encoding="utf-8")
    _expect_failure(root, capsys, "executor-personas.yaml cannot be read for rule (l)")


_APP_ROW = "gates.verdict_app.app_id"


def test_real_contract_passes_rule_m(root: Path) -> None:
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []
    data = yaml.safe_load((root / _CONTRACT).read_text(encoding="utf-8"))
    app_id = verdict_app_id((root / _CONTRACT).read_text(encoding="utf-8"))
    assert isinstance(app_id, int) and app_id > 0
    assert _row(data, _APP_ROW)["defaults"] == {"local": app_id, "cloud": app_id}


def _drop_app_row(d: dict[str, Any]) -> None:
    d["settings"].remove(_row(d, _APP_ROW))


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (_drop_app_row, "gates.verdict_app.app_id row is missing"),
        (lambda d: _row(d, _APP_ROW).update(kind="machine"), "must be kind project with a null variable"),
        (lambda d: _row(d, _APP_ROW).update(variable="OTL_APP"), "must be kind project with a null variable"),
        (lambda d: _row(d, _APP_ROW).update(defaults={"local": 5, "cloud": None}), "must be equal"),
        (lambda d: _row(d, _APP_ROW).update(defaults={"local": "7", "cloud": "7"}), "null or a positive integer"),
        (lambda d: _row(d, _APP_ROW).update(defaults={"local": True, "cloud": True}), "null or a positive integer"),
        (lambda d: _row(d, _APP_ROW).update(defaults={"local": 0, "cloud": 0}), "null or a positive integer"),
        (lambda d: _row(d, _APP_ROW).update(defaults={"local": -3, "cloud": -3}), "null or a positive integer"),
    ],
    ids=["missing", "kind", "variable", "split", "string", "bool", "zero", "negative"],
)
def test_rule_m_rejects_a_bad_verdict_app_row(
    root: Path, capsys: pytest.CaptureFixture[str], mutate: Callable[[dict[str, Any]], None], needle: str
) -> None:
    _mutate(root, mutate)
    _expect_failure(root, capsys, needle)


def _set_files(**values: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["files"].update(values)


def test_paths_are_read_from_the_files_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, _set_files(project_file="cfg/settings.yaml"))
    (root / "cfg").mkdir()
    (root / "cfg" / "settings.yaml").write_text("gates:\n  plan_critic:\n    verdict_source: actions\n", encoding="utf-8")
    _expect_failure(root, capsys, "cfg/settings.yaml sets a gate no reader reads")


def test_resolved_row_home_reads_the_files_key(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, _set_files(project_file="cfg/settings.yaml"))
    _mutate(
        root,
        lambda d: _row(d, "clouds.aws.region")["this_repository"].update(status="resolved", current_home="cfg/settings.yaml"),
    )
    _expect_failure(root, capsys, "resolved row names 'cfg/settings.yaml', which does not exist")


def test_retired_path_present_is_a_finding(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, _set_files(retired=["old/settings.yaml"]))
    (root / "old").mkdir()
    (root / "old" / "settings.yaml").write_text("other: 1\n", encoding="utf-8")
    _expect_failure(root, capsys, "old/settings.yaml is retired and must not exist")


def test_retired_folder_or_absent_path_is_not_a_finding(root: Path) -> None:
    _mutate(root, _set_files(retired=["old/settings.yaml", "gone/settings.yaml"]))
    (root / "old" / "settings.yaml").mkdir(parents=True)
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []


@pytest.mark.parametrize(
    ("values", "needle"),
    [
        ({"project_file": "/abs/settings.yaml"}, "must be a normalised relative path"),
        ({"project_file": "./ontheloop/settings.yaml"}, "must be a normalised relative path"),
        ({"project_file": "ontheloop//settings.yaml"}, "must be a normalised relative path"),
        ({"project_file": "ontheloop\\settings.yaml"}, "must be a normalised relative path"),
        ({"project_file": "../settings.yaml"}, "must be a normalised relative path"),
        ({"project_file": "ontheloop/settings.toml"}, "must be a .yaml file"),
        ({"project_file": "ontheloop/"}, "must not end with '/'"),
        ({"local_root": "state"}, "must end with '/'"),
        ({"local_root": "./"}, "must be a normalised relative path"),
        ({"local_root": "/"}, "must be a normalised relative path"),
        ({"local_root": "state/", "project_file": "state/settings.yaml"}, "sits under files.local_root"),
        ({"retired": ["../old.yaml"]}, "files.retired entry '../old.yaml' must be a normalised relative path"),
        ({"retired": ["old/"]}, "files.retired entry 'old/' must not end with '/'"),
        ({"project_file": "cfg/s.yaml", "retired": ["cfg/s.yaml"]}, "names the settings file or per-clone state"),
        ({"project_file": "cfg/s.yaml", "retired": ["CFG/S.yaml"]}, "names the settings file or per-clone state"),
        ({"local_root": "state/", "retired": ["state/config.yaml"]}, "names the settings file or per-clone state"),
    ],
)
def test_files_shape_is_checked(root: Path, capsys: pytest.CaptureFixture[str], values: dict[str, Any], needle: str) -> None:
    _mutate(root, _set_files(**values))
    _expect_failure(root, capsys, needle)


@pytest.mark.parametrize("files", [None, {"project_file": "x.yaml"}, {"project_file": 1, "local_root": "a/", "retired": []}])
def test_files_block_that_does_not_load_fails(root: Path, capsys: pytest.CaptureFixture[str], files: Any) -> None:
    def _put(d: dict[str, Any]) -> None:
        if files is None:
            del d["files"]
        else:
            d["files"] = files

    _mutate(root, _put)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == ["Project configuration contract"]


def test_retired_platform_file_is_a_finding(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    files = yaml.safe_load((_REPO / _CONTRACT).read_text(encoding="utf-8"))["files"]
    assert files == {
        "project_file": "ontheloop/project.yaml",
        "local_root": "ontheloop/.local/",
        "retired": ["ontheloop/platform.yaml"],
    }
    _touch(root, "ontheloop/platform.yaml")
    _expect_failure(
        root, capsys, "ontheloop/platform.yaml is retired and must not exist; the settings file is ontheloop/project.yaml"
    )


def test_clone_file_lives_under_ontheloop_local() -> None:
    files = yaml.safe_load((_REPO / _CONTRACT).read_text(encoding="utf-8"))["files"]
    assert files["local_root"] == "ontheloop/.local/"
    grammar = yaml.safe_load((_REPO / "docs/contracts/visual-grammar.yaml").read_text(encoding="utf-8"))["rendered_output"]
    assert grammar["default_folder"].startswith(files["local_root"])
    assert re.search(grammar["never_commit_regex"], "ontheloop/.local/maps/x.svg")
    hooks = yaml.safe_load((_REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
    hook = next(h for r in hooks for h in r.get("hooks", []) if h["id"] == "block-rendered-maps")
    assert hook["files"] == grammar["never_commit_regex"]
    local_hook = next(h for r in hooks for h in r.get("hooks", []) if h["id"] == "block-local-state")
    bare = files["local_root"].rstrip("/")
    assert local_hook["language"] == "system" and local_hook["always_run"] is True and local_hook["pass_filenames"] is False
    assert f'":(icase){bare}"' in local_hook["entry"]
    folder, _, leaf = bare.rpartition("/")
    assert f"/{leaf}" in (_REPO / folder / ".gitignore").read_text(encoding="utf-8").splitlines()
    root_lines = (_REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert not [x for x in root_lines if not x.startswith("#") and x.lstrip("/").startswith(bare)]
    for probe in (files["local_root"] + "probe", bare):
        done = subprocess.run(
            ["git", "check-ignore", "-v", "--no-index", probe], cwd=_REPO, capture_output=True, text=True, encoding="utf-8"
        )
        assert done.returncode == 0 and done.stdout.startswith(f"{folder}/.gitignore:"), done.stdout + done.stderr


def test_local_state_hook_reads_the_index(tmp_path: Path) -> None:
    hooks = yaml.safe_load((_REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
    entry = shlex.split(next(h for r in hooks for h in r.get("hooks", []) if h["id"] == "block-local-state")["entry"])

    def hook_rc(name: str, mode: str, path: str) -> int:
        repo = tmp_path / name
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        if mode:
            blob = subprocess.run(
                ["git", "hash-object", "-w", "--stdin"], cwd=repo, input="x", capture_output=True, text=True, check=True
            ).stdout.strip()
            subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}"], cwd=repo, check=True)
        return subprocess.run(entry, cwd=repo, capture_output=True, text=True).returncode

    assert hook_rc("dangling", "120000", "ontheloop/.local") != 0
    assert hook_rc("gitlink", "160000", "ontheloop/.local") != 0
    assert hook_rc("file", "100644", "ontheloop/.local/config.yaml") != 0
    assert hook_rc("case", "100644", "ontheloop/.LOCAL/p") != 0
    assert hook_rc("near", "100644", "ontheloop/.localfoo/q") == 0
    assert hook_rc("settings", "100644", "ontheloop/project.yaml") == 0
    assert hook_rc("empty", "", "") == 0


def _failure_text(root: Path, capsys: pytest.CaptureFixture[str]) -> str:
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    out = capsys.readouterr().out
    assert failed == ["Project configuration contract"], out
    return out


def test_rows_carry_a_type_by_kind(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "clouds.aws.region").pop("type"))
    _expect_failure(root, capsys, "setting clouds.aws.region: a project or machine row with a file home needs a type")
    _mutate(root, lambda d: _row(d, "clouds.aws.region").update(type="string"))
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token").update(type="string"))
    _expect_failure(root, capsys, "ports.change_surface.github.token: carries a type")
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token").pop("type"))
    _mutate(root, lambda d: _row(d, "project.capability_class.members").update(variable="OTL_MEMBERS"))
    _expect_failure(root, capsys, "a mapping row takes no variable")
    _mutate(root, lambda d: _row(d, "project.capability_class.members").update(variable=None))
    cases = [
        ({"enum": []}, "enum needs a non-empty list of unique strings"),
        ({"enum": ["a", "a"]}, "enum needs a non-empty list of unique strings"),
        ({"enum": ["a"], "extra": 1}, "Extra inputs are not permitted"),
        ("float", "is not one of"),
    ]
    for bad, needle in cases:
        _mutate(root, lambda d, bad=bad: _row(d, "gates.plan_critic.advisory_runs").update(type=bad))
        _expect_failure(root, capsys, needle)


def test_defaults_conform_to_type(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: _row(d, "gates.verdict_app.app_id")["defaults"].update(local="5817535", cloud="5817535"))
    _expect_failure(root, capsys, "gates.verdict_app.app_id: defaults.local is not a value of the row's type")
    _mutate(root, lambda d: _row(d, "gates.verdict_app.app_id")["defaults"].update(local=True, cloud=True))
    _expect_failure(root, capsys, "gates.verdict_app.app_id: defaults.local is not a value of the row's type")
    _mutate(root, lambda d: _row(d, "gates.verdict_app.app_id")["defaults"].update(local=5817535, cloud=5817535))
    _mutate(root, lambda d: _row(d, "gates.plan_critic.advisory_runs")["defaults"].update(local="maybe", cloud="maybe"))
    _expect_failure(root, capsys, "gates.plan_critic.advisory_runs: defaults.local is not a value of the row's type")


def _set_layers(row_id: str, **layers: Any) -> Callable[[dict[str, Any]], None]:
    def apply(d: dict[str, Any]) -> None:
        row = _row(d, row_id)
        row["layers"] = {**row.get("layers", {}), **layers}

    return apply


_GATE = "gates.plan_critic.verdict_source"


@pytest.mark.parametrize(
    ("layers", "needle"),
    [
        ({"use": ["nonsense", "built_in_default"]}, "layers.use must be a non-empty proper subsequence"),
        ({"use": ["built_in_default", "project_file"]}, "layers.use must be a non-empty proper subsequence"),
        ({"use": ["project_file", "project_file"]}, "layers.use must be a non-empty proper subsequence"),
        ({"use": []}, "layers.use must be a non-empty proper subsequence"),
        (
            {"use": ["flag", "override_variable", "clone_file", "project_file", "built_in_default"]},
            "layers.use must be a non-empty proper subsequence",
        ),
        ({"use": ["built_in_default"]}, "layers.use omits ['project_file'], a file home the row names"),
        ({"by": []}, "layers.by must be a non-empty list"),
        ({"by": ["Decision 264 cl.4"]}, "does not match id_grammar.pattern"),
        ({"by": ["dec-264#c4"]}, "must be an otl clause id"),
        ({"by": ["otl-264"]}, "must be an otl clause id"),
        ({"by": ["otl-224#c3"]}, "cites Decision 224"),
        ({"by": ["otl-999#c1"]}, "names no existing Decision"),
        ({"extra": 1}, "extra"),
    ],
)
def test_layers_are_an_ordered_subset_of_precedence(
    root: Path, capsys: pytest.CaptureFixture[str], layers: dict[str, Any], needle: str
) -> None:
    _mutate(root, _set_layers(_GATE, **layers))
    assert needle in _failure_text(root, capsys)


def test_layers_on_a_secret_row_and_a_missing_grammar_fail(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(
        root, lambda d: _row(d, "ports.change_surface.github.token").update(layers={"use": ["flag"], "by": ["otl-264#c4"]})
    )
    assert "layers apply only to a project or machine row" in _failure_text(root, capsys)
    _mutate(root, lambda d: _row(d, "ports.change_surface.github.token").pop("layers"))
    (root / "docs/contracts/decision-entry.yaml").unlink()
    assert "id_grammar.pattern cannot be used for rule (q)" in _failure_text(root, capsys)
    (root / "docs/contracts/decision-entry.yaml").write_text("id_grammar: {}\n", encoding="utf-8")
    assert "id_grammar.pattern cannot be used for rule (q)" in _failure_text(root, capsys)


def test_settings_file_spec_needs_versions(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _mutate(root, lambda d: d["settings_file"].update(versions=[]))
    _expect_failure(root, capsys, "versions needs a non-empty list of positive integers")


def test_rows_without_layers_pass_rule_q(root: Path) -> None:
    def drop(d: dict[str, Any]) -> None:
        [r.pop("layers", None) for r in d["settings"]]

    _mutate(root, drop)
    _seed_every_reader(root)
    failed: list[str] = []
    validate_project_configuration(failed, root=root)
    assert failed == []


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("schema_version: 1\nports: {nosuchport: {adapter: x}}\n", "ports.nosuchport is not a port"),
        ("schema_version: 1\nports: {verdict_plane: {adapter: nope}}\n", "ports.verdict_plane.adapter is not an adapter"),
    ],
)
def test_settings_file_ports_are_cross_checked(root: Path, capsys: pytest.CaptureFixture[str], text: str, needle: str) -> None:
    _project_file(root).write_text(text, encoding="utf-8")
    _expect_failure(root, capsys, needle)


def test_unreadable_settings_file_is_one_finding(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _project_file(root)
    real = Path.read_text

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == target:
            raise PermissionError("denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    _expect_failure(root, capsys, "cannot be read (PermissionError)")
