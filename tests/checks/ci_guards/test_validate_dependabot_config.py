"""Tests for validate_dependabot_config() -- dependabot pip-group denylist exclusion guard."""

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.ci_guards.validate_dependabot_config import validate_dependabot_config
from scripts.ci_rca.taxonomy import load_taxonomy
from scripts.paths import role_rel
from tests.fixtures.validate_module import _validate

_MODULE = "scripts.checks.ci_guards.validate_dependabot_config"
_ROOT = Path(__file__).resolve().parents[3]
_CHECK = "validate_dependabot_config"

_VALID_SCRIPT = '_DENIED_DEPENDENCIES="duckdb ducklake"\n'

_PROVIDER_ENTRY = """\
  - package-ecosystem: "terraform"
    directory: "/terraform/github"
    schedule:
      interval: "weekly"
"""

_VALID_CONFIG = f"""\
version: 2
updates:
{_PROVIDER_ENTRY}
  - package-ecosystem: "pip"
    directory: "/"
    groups:
      minor-and-patch:
        update-types:
          - "minor"
          - "patch"
        exclude-patterns:
          - "duckdb"
          - "ducklake"
    open-pull-requests-limit: 5

  - package-ecosystem: "github-actions"
    directory: "/"
    cooldown:
      default-days: 7
    groups:
      minor-and-patch:
        update-types:
          - "minor"
          - "patch"
        exclude-patterns:
          - "example-org/egress-filter"
    open-pull-requests-limit: 5
"""

_ACTION = "example-org/egress-filter"
_VALID_EGRESS = f"filter:\n  action: {_ACTION}\n"
_EXCLUSION = f'        exclude-patterns:\n          - "{_ACTION}"\n'


def _write(
    tmp_path: Path, *, script: str = _VALID_SCRIPT, config: str = _VALID_CONFIG, egress: str | None = _VALID_EGRESS
) -> None:
    if egress is not None:
        egress_path = tmp_path / role_rel("persona_verdict_egress")
        egress_path.parent.mkdir(parents=True, exist_ok=True)
        egress_path.write_text(egress, encoding="utf-8")
    script_path = tmp_path / "scripts" / "ci" / "dependabot_auto_merge.sh"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script, encoding="utf-8")
    (tmp_path / ".github").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".github" / "dependabot.yml").write_text(config, encoding="utf-8")


def _run(tmp_path: Path) -> list[str]:
    with patch(f"{_MODULE}._common.ROOT", tmp_path):
        failed: list[str] = []
        validate_dependabot_config(failed)
    return failed


class TestPassPath:
    def test_passes_against_the_real_repo_config(self) -> None:
        failed: list[str] = []
        validate_dependabot_config(failed)
        assert failed == []

    def test_passes_with_well_formed_isolated_fixture(self, tmp_path: Path) -> None:
        _write(tmp_path)
        assert _run(tmp_path) == []

    def test_dependabot_keeps_harden_runner_out_of_grouped_updates(self) -> None:
        config = yaml.safe_load((_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
        egress = yaml.safe_load((_ROOT / role_rel("persona_verdict_egress")).read_text(encoding="utf-8"))
        groups = [
            group
            for entry in config["updates"]
            if entry["package-ecosystem"] == "github-actions"
            for group in entry.get("groups", {}).values()
        ]
        assert groups
        assert all(egress["filter"]["action"] in group["exclude-patterns"] for group in groups)

    def test_dependabot_watches_the_github_provider(self) -> None:
        config = yaml.safe_load((_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
        entries = [entry for entry in config["updates"] if entry["package-ecosystem"] == "terraform"]
        assert entries == [
            {"package-ecosystem": "terraform", "directory": "/terraform/github", "schedule": {"interval": "weekly"}}
        ]


class TestExclusionFailPath:
    def test_group_with_no_exclude_patterns_key_at_all_fails(self, tmp_path: Path) -> None:
        config = """\
version: 2
updates:
  - package-ecosystem: "pip"
    directory: "/"
    groups:
      minor-and-patch:
        update-types:
          - "minor"
          - "patch"
    open-pull-requests-limit: 5
"""
        _write(tmp_path, config=config)
        failed = _run(tmp_path)
        assert any("excludes every denylisted dependency" in f for f in failed)

    def test_exclude_patterns_missing_one_denied_name_fails(self, tmp_path: Path) -> None:
        # Fail-path fixture: a literal missing exactly one denied name IS the condition under
        # test (Decision 187's derive-don't-enumerate exemption for fail-path fixtures).
        config = _VALID_CONFIG.replace('          - "ducklake"\n', "")
        _write(tmp_path, config=config)
        failed = _run(tmp_path)
        assert any("excludes every denylisted dependency" in f for f in failed)

    def test_non_pip_ecosystem_group_is_never_examined(self, tmp_path: Path) -> None:
        """The github-actions group in _VALID_CONFIG carries no pip denylist name and still passes
        -- the denylist assertion is scoped to package-ecosystem: pip only."""
        _write(tmp_path)
        assert _run(tmp_path) == []

    def test_updates_key_not_a_list_yields_no_pip_updates(self, tmp_path: Path) -> None:
        """A structurally malformed `updates:` value is not a groups.yaml concern of this check --
        it examines zero groups rather than raising. Only the provider-entry leg reports it."""
        _write(tmp_path, config="version: 2\nupdates: not-a-list\n")
        (finding,) = _run(tmp_path)
        assert "/terraform/github" in finding

    def test_pip_update_with_no_groups_key_is_skipped_not_examined(self, tmp_path: Path) -> None:
        """A pip update entry with no `groups:` mapping at all contributes zero examined groups and
        must not fail -- only a real group can carry (or omit) exclude-patterns."""
        config = f"""\
version: 2
updates:
{_PROVIDER_ENTRY}
  - package-ecosystem: "pip"
    directory: "/"
    open-pull-requests-limit: 5
  - package-ecosystem: "github-actions"
    directory: "/"
    cooldown:
      default-days: 7
"""
        _write(tmp_path, config=config)
        assert _run(tmp_path) == []


class TestCooldownLeg:
    def test_github_actions_without_cooldown_fails(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace("    cooldown:\n      default-days: 7\n", ""))
        assert any("cooldown" in f for f in _run(tmp_path))

    def test_github_actions_cooldown_below_seven_days_fails(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace("default-days: 7", "default-days: 6"))
        assert any("cooldown" in f for f in _run(tmp_path))

    def test_github_actions_cooldown_not_an_int_fails(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace("default-days: 7", 'default-days: "7"'))
        assert any("cooldown" in f for f in _run(tmp_path))

    def test_config_without_github_actions_entry_fails(self, tmp_path: Path) -> None:
        config = _VALID_CONFIG.split('  - package-ecosystem: "github-actions"')[0]
        _write(tmp_path, config=config)
        assert any("cooldown" in f for f in _run(tmp_path))

    def test_github_actions_cooldown_seven_days_passes(self, tmp_path: Path) -> None:
        _write(tmp_path)
        assert _run(tmp_path) == []


def _with_ignore(block: str) -> str:
    return _VALID_CONFIG.replace(_EXCLUSION, _EXCLUSION + block)


class TestActionsExclusionLeg:
    def test_github_actions_group_without_filter_action_exclusion_fails(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace(_EXCLUSION, ""))
        assert any(f"excludes {_ACTION}" in f for f in _run(tmp_path))

    @pytest.mark.parametrize("other", ["example-org/other", "example-org/*"])
    def test_exclusion_not_naming_the_action_exactly_fails(self, tmp_path: Path, other: str) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace(f'- "{_ACTION}"', f'- "{other}"'))
        assert any(f"excludes {_ACTION}" in f for f in _run(tmp_path))

    def test_ignore_rule_naming_the_action_fails(self, tmp_path: Path) -> None:
        block = f'    ignore:\n      - dependency-name: "{_ACTION.upper()}"\n        update-types: ["x"]\n'
        _write(tmp_path, config=_with_ignore(block))
        assert any("ignore rule" in f for f in _run(tmp_path))

    @pytest.mark.parametrize("pattern", ["example-org/*", "*"])
    def test_wildcard_ignore_rule_covering_filter_action_fails(self, tmp_path: Path, pattern: str) -> None:
        _write(tmp_path, config=_with_ignore(f'    ignore:\n      - dependency-name: "{pattern}"\n'))
        assert any("ignore rule" in f for f in _run(tmp_path))

    @pytest.mark.parametrize("rule", ['versions: ["1.x"]', "dependency-name: 7"])
    def test_ignore_rule_without_string_dependency_name_fails(self, tmp_path: Path, rule: str) -> None:
        _write(tmp_path, config=_with_ignore(f"    ignore:\n      - {rule}\n"))
        assert any("ignore rule" in f for f in _run(tmp_path))

    @pytest.mark.parametrize("block", ["    ignore: nope\n", "    ignore:\n      - nope\n"])
    def test_malformed_ignore_block_fails(self, tmp_path: Path, block: str) -> None:
        _write(tmp_path, config=_with_ignore(block))
        assert any("ignore rule" in f for f in _run(tmp_path))

    def test_ignore_rule_for_another_action_passes(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_with_ignore('    ignore:\n      - dependency-name: "example-org/other"\n'))
        assert _run(tmp_path) == []

    @pytest.mark.parametrize("egress", [None, "filter: [", "- a list\n"])
    def test_unreadable_egress_config_fails(self, tmp_path: Path, egress: str | None) -> None:
        _write(tmp_path, egress=egress)
        assert any("filter.action" in f for f in _run(tmp_path))

    @pytest.mark.parametrize("egress", ["filter: {}\n", 'filter:\n  action: ""\n', "filter:\n  action: 7\n"])
    def test_missing_empty_or_non_string_filter_action_fails(self, tmp_path: Path, egress: str) -> None:
        _write(tmp_path, egress=egress)
        assert any("filter.action" in f for f in _run(tmp_path))

    @pytest.mark.parametrize(
        "groups", ["    groups: nope\n", "    groups:\n      minor-and-patch: nope\n"], ids=["groups", "group"]
    )
    def test_groups_or_group_not_a_mapping_fails(self, tmp_path: Path, groups: str) -> None:
        head, actions = _VALID_CONFIG.split('  - package-ecosystem: "github-actions"')
        actions = actions.split("    groups:")[0] + groups
        _write(tmp_path, config=f'{head}  - package-ecosystem: "github-actions"{actions}')
        assert any("github-actions group" in f for f in _run(tmp_path))

    def test_github_actions_entry_without_groups_passes(self, tmp_path: Path) -> None:
        head, actions = _VALID_CONFIG.split('  - package-ecosystem: "github-actions"')
        _write(tmp_path, config=f'{head}  - package-ecosystem: "github-actions"{actions.split("    groups:")[0]}')
        assert _run(tmp_path) == []

    def test_pre_globs_include_the_egress_config(self) -> None:
        entry = next(s for s in registry.pre_sequence() if s.name == _CHECK)
        rel = role_rel("persona_verdict_egress")
        assert rel in entry.pre_globs
        assert _validate._should_run_in_pre(entry.pre_globs, {rel}, True)

    def test_check_module_restates_no_filter_action_literal(self) -> None:
        egress = yaml.safe_load((_ROOT / role_rel("persona_verdict_egress")).read_text(encoding="utf-8"))
        source = (_ROOT / "scripts/checks/ci_guards/validate_dependabot_config.py").read_text(encoding="utf-8")
        assert egress["filter"]["action"].split("/")[-1] not in source


class TestGithubProviderLeg:
    def test_missing_entry_fails(self, tmp_path: Path) -> None:
        _write(tmp_path, config=_VALID_CONFIG.replace(_PROVIDER_ENTRY, ""))
        assert any("/terraform/github" in f for f in _run(tmp_path))

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ('"weekly"\n', '"weekly"\n    ignore:\n      - dependency-name: "*"\n'),
            ('"weekly"\n', '"weekly"\n    allow:\n      - dependency-name: "other"\n'),
            ('"weekly"\n', '"weekly"\n    open-pull-requests-limit: 0\n'),
            ('interval: "weekly"', 'interval: "monthly"'),
            ('interval: "weekly"', "{}"),
            ('\n      interval: "weekly"', ""),
        ],
    )
    def test_a_setting_that_could_silence_it_fails(self, tmp_path: Path, old: str, new: str) -> None:
        entry = _PROVIDER_ENTRY.replace(old, new)
        assert entry != _PROVIDER_ENTRY
        _write(tmp_path, config=_VALID_CONFIG.replace(_PROVIDER_ENTRY, entry))
        assert any("/terraform/github" in f for f in _run(tmp_path))


class TestDenylistParseFailPath:
    def test_unparseable_denylist_fails_loudly(self, tmp_path: Path) -> None:
        _write(tmp_path, script="# no _DENIED_DEPENDENCIES literal here\n")
        failed = _run(tmp_path)
        assert any("could not parse _DENIED_DEPENDENCIES" in f for f in failed)

    def test_empty_denylist_fails_loudly(self, tmp_path: Path) -> None:
        _write(tmp_path, script='_DENIED_DEPENDENCIES=""\n')
        failed = _run(tmp_path)
        assert any("_DENIED_DEPENDENCIES parsed empty" in f for f in failed)

    def test_missing_script_fails(self, tmp_path: Path) -> None:
        (tmp_path / ".github").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".github" / "dependabot.yml").write_text(_VALID_CONFIG, encoding="utf-8")
        failed = _run(tmp_path)
        assert any("denylist script unreadable" in f for f in failed)

    def test_missing_config_fails(self, tmp_path: Path) -> None:
        script_path = tmp_path / "scripts" / "ci" / "dependabot_auto_merge.sh"
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(_VALID_SCRIPT, encoding="utf-8")
        failed = _run(tmp_path)
        assert any("dependabot config unreadable" in f for f in failed)


class TestAccountingDeclaration:
    """Decision 170: a new check must declare examined()/skipped() on every reachable exit path."""

    def test_examined_is_declared_on_the_pass_path(self, tmp_path: Path) -> None:
        _write(tmp_path)
        with patch(f"{_MODULE}._common.ROOT", tmp_path), registry.outcome_scope("validate_dependabot_config"):
            failed: list[str] = []
            validate_dependabot_config(failed)
        declaration = registry.pop_declaration()
        assert declaration is not None
        assert declaration.kind == "examined"
        assert declaration.count >= 1
        assert declaration.unit == "dependabot_pip_groups"

    def test_examined_is_declared_when_the_denylist_is_unparseable(self, tmp_path: Path) -> None:
        _write(tmp_path, script="# nothing to parse\n")
        with patch(f"{_MODULE}._common.ROOT", tmp_path), registry.outcome_scope("validate_dependabot_config"):
            failed: list[str] = []
            validate_dependabot_config(failed)
        declaration = registry.pop_declaration()
        assert declaration is not None
        assert declaration.kind == "examined"
        assert declaration.count == 0


class TestTaxonomyRegistration:
    def test_taxonomy_row_exists(self) -> None:
        taxonomy = load_taxonomy()
        assert taxonomy["function_to_category"][_CHECK] == "code_regression"
