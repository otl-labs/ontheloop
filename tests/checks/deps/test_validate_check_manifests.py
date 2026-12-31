"""Mirror test for scripts/checks/deps/validate_check_manifests.py (Decision 168/169): the
grammar evaluator FAILS on an f-string module value, a "module:attr" colon form, a module that
resolves to no graph node, and a segment token present in _schema.py's SEGMENT_TOKENS but not the
contract's declared_segment_tokens (or vice versa). Each negative case is asserted to FAIL; the
clean tree is asserted to pass -- a suite that only asserted the clean case would be vacuous.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import networkx as nx
import pytest

from scripts.checks.deps.validate_check_manifests import validate_check_manifests

_VALID_CONTRACT = """\
contract:
  id: check-manifest
  class: D
  contract_version: 1
  status: ratified
  ratified_via: "test fixture"
  subject: check-manifest
  evaluator:
    check: validate_check_manifests
amendment_log: []
domains:
  fake_domain: What a test plants.
entry_grammar:
  declared_segment_tokens:
    - full_after_lint
    - full_after_unit_tests
    - full_after_terraform_checks
    - full_after_dependency_health
    - full_after_ensure_fresh_dq
"""


def _write_tree(tmp_path: Path, manifest_body: str, contract_text: str = _VALID_CONTRACT) -> None:
    manifest_dir = tmp_path / "scripts" / "checks" / "fake_domain"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "_manifest.py").write_text(manifest_body, encoding="utf-8")
    contracts_dir = tmp_path / "docs" / "contracts"
    contracts_dir.mkdir(parents=True)
    (contracts_dir / "check-manifest.yaml").write_text(contract_text, encoding="utf-8")


def _run(tmp_path: Path, graph_nodes: tuple[str, ...] = ("scripts.checks.fake_domain.validate_x",)) -> list[str]:
    graph = nx.DiGraph()
    for node in graph_nodes:
        graph.add_node(node)
    failed: list[str] = []
    with (
        patch("scripts.checks.deps.validate_check_manifests._common.ROOT", tmp_path),
        patch("scripts.dependency_graph.build_graph", return_value=graph),
    ):
        validate_check_manifests(failed)
    return failed


_ENTRY_LITERAL = (
    "from scripts.checks._schema import Entry\n\n"
    'ENTRIES = (Entry(name="validate_x", module="scripts.checks.fake_domain.validate_x", attr="validate_x"),)\n'
)


class TestCleanTreePasses:
    def test_clean_tree_passes(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL)
        assert _run(tmp_path) == []

    def test_real_repo_tree_passes(self) -> None:
        """Unlike every other test in this module, this one does NOT patch _common.ROOT -- it
        scans the REAL 18 production manifests. This is the sole test in this file that a
        mutation to a real scripts/checks/<domain>/_manifest.py file can ever redden; every
        other test here is isolated to a synthetic tmp_path fixture."""
        failed: list[str] = []
        validate_check_manifests(failed)
        assert failed == []


class TestFStringModuleValueFails:
    def test_f_string_module_value_fails(self, tmp_path: Path) -> None:
        body = (
            "from scripts.checks._schema import Entry\n\n"
            '_stem = "validate_x"\n'
            'ENTRIES = (Entry(name="validate_x", module=f"scripts.checks.fake_domain.{_stem}", attr="validate_x"),)\n'
        )
        _write_tree(tmp_path, body)
        failed = _run(tmp_path)
        assert any("bare string-literal constant" in f for f in failed), failed


class TestColonFormFails:
    def test_colon_form_fails(self, tmp_path: Path) -> None:
        body = (
            "from scripts.checks._schema import Entry\n\n"
            'ENTRIES = (Entry(name="validate_x", module="scripts.checks.fake_domain:validate_x", attr="validate_x"),)\n'
        )
        _write_tree(tmp_path, body)
        failed = _run(tmp_path, graph_nodes=())
        assert any("colon" in f for f in failed), failed


class TestUnresolvableModuleFails:
    def test_module_not_in_dependency_graph_fails(self, tmp_path: Path) -> None:
        body = (
            "from scripts.checks._schema import Entry\n\n"
            'ENTRIES = (Entry(name="validate_x", module="scripts.checks.fake_domain.does_not_exist", attr="validate_x"),)\n'
        )
        _write_tree(tmp_path, body)
        failed = _run(tmp_path, graph_nodes=())
        assert any("does not resolve to a real" in f for f in failed), failed


class TestSegmentTokenMismatchFails:
    def test_schema_token_absent_from_contract_fails(self, tmp_path: Path) -> None:
        contract = _VALID_CONTRACT.replace("    - full_after_ensure_fresh_dq\n", "")
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text=contract)
        failed = _run(tmp_path)
        assert any("SEGMENT_TOKENS" in f for f in failed), failed

    def test_contract_token_absent_from_schema_fails(self, tmp_path: Path) -> None:
        contract = _VALID_CONTRACT + "    - an_extra_token_not_in_schema\n"
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text=contract)
        failed = _run(tmp_path)
        assert any("SEGMENT_TOKENS" in f for f in failed), failed


class TestMissingFieldFails:
    def test_entry_missing_module_kwarg_fails(self, tmp_path: Path) -> None:
        """An Entry() call that omits `module=` entirely (not merely a non-literal value) exercises
        _kwarg_value's not-found return distinctly from the wrong-type branch above."""
        body = 'from scripts.checks._schema import Entry\n\nENTRIES = (Entry(name="validate_x"),)\n'
        _write_tree(tmp_path, body)
        failed = _run(tmp_path)
        assert any("is missing `module=`" in f for f in failed), failed

    def test_unnamed_entry_uses_placeholder_display_name(self, tmp_path: Path) -> None:
        """An Entry() with no `name=` kwarg still produces a readable failure message via the
        "<unnamed>" placeholder rather than raising."""
        body = (
            'from scripts.checks._schema import Entry\n\nENTRIES = (Entry(module="scripts.checks.fake_domain.validate_x"),)\n'
        )
        _write_tree(tmp_path, body)
        failed = _run(tmp_path)
        assert any("<unnamed>" in f and "`name=` is not a string literal" in f for f in failed), failed


class TestAttrIsTheName:
    def _failed(self, tmp_path: Path, attr: str) -> list[str]:
        body = (
            "from scripts.checks._schema import Entry\n\n"
            f'ENTRIES = (Entry(name="validate_x", module="scripts.checks.fake_domain.validate_x"{attr}),)\n'
        )
        _write_tree(tmp_path, body)
        return _run(tmp_path)

    def test_an_omitted_attr_passes(self, tmp_path: Path) -> None:
        assert self._failed(tmp_path, "") == []

    def test_a_written_attr_that_differs_from_the_name_fails(self, tmp_path: Path) -> None:
        failed = self._failed(tmp_path, ', attr="validate_y"')
        assert len(failed) == 1 and "attr='validate_y' is not its name" in failed[0], failed

    def test_a_written_attr_that_is_not_a_literal_fails(self, tmp_path: Path) -> None:
        failed = self._failed(tmp_path, ', attr=f"validate_{1}"')
        assert any("`attr=` is not a bare" in f for f in failed), failed


class TestPlacement:
    """Where an Entry may be written, read from disk: a misplaced one fails and is named (rec-6914)."""

    _ENTRY = 'ENTRIES = (Entry(name="{name}", module="scripts.checks.{package}.validate_x"),)\n'
    _IMPORT = "from scripts.checks._schema import Entry\n\n"

    def _failed(self, tmp_path: Path, files: dict[str, str], contract: str = _VALID_CONTRACT) -> list[str]:
        _write_tree(tmp_path, _ENTRY_LITERAL, contract)
        for rel, body in files.items():
            path = tmp_path / "scripts" / "checks" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        return _run(tmp_path, ("scripts.checks.fake_domain.validate_x", "scripts.checks.other.validate_x"))

    def _two_domains(self) -> str:
        return _VALID_CONTRACT.replace("  fake_domain:", "  other: A second one.\n  fake_domain:")

    def test_an_entry_for_another_packages_module_fails(self, tmp_path: Path) -> None:
        body = self._IMPORT + self._ENTRY.format(name="validate_y", package="fake_domain")
        failed = self._failed(tmp_path, {"other/_manifest.py": body}, self._two_domains())
        assert len(failed) == 1 and "not in this manifest's own package, scripts/checks/other/" in failed[0], failed

    def test_a_name_in_two_manifests_fails(self, tmp_path: Path) -> None:
        body = self._IMPORT + self._ENTRY.format(name="validate_x", package="other")
        failed = self._failed(tmp_path, {"other/_manifest.py": body}, self._two_domains())
        assert len(failed) == 1 and "is also declared in scripts/checks/fake_domain/_manifest.py" in failed[0], failed

    def test_a_manifest_outside_the_pattern_fails(self, tmp_path: Path) -> None:
        entry = self._ENTRY.format(name="validate_y", package="fake_domain")
        by_module = "from scripts.checks import _schema\n\n" + entry.replace("Entry(", "_schema.Entry(")
        files = {"fake_domain/_manifest_more.py": self._IMPORT + entry, "fake_domain/deep/_manifest.py": by_module}
        failed = self._failed(tmp_path, files)
        assert len(failed) == 2 and all("builds an Entry outside" in message for message in failed), failed

    @pytest.mark.parametrize(
        "body",
        [
            "from .._schema import Entry\n\nMORE = (Entry(),)\n",
            "from scripts.checks._schema import *\n\nMORE = (Entry(),)\n",
            "import scripts.checks._schema as s\n\nMORE = (s.Entry(),)\n",
            "from scripts.checks import _schema as sch\n\nMORE = (sch.Entry(),)\n",
            "from scripts.checks import registry\n\nMORE = (registry.Entry(),)\n",
            "from scripts.checks.registry import Entry\n\nMORE = (Entry(),)\n",
            "from scripts.checks.fake_domain._manifest import Entry\n\nMORE = (Entry(),)\n",
        ],
    )
    def test_an_entry_reached_by_another_route_fails(self, tmp_path: Path, body: str) -> None:
        failed = self._failed(tmp_path, {"fake_domain/more.py": body})
        assert len(failed) == 1 and "builds an Entry outside" in failed[0], failed

    def test_an_entry_bound_to_another_name_fails(self, tmp_path: Path) -> None:
        body = self._IMPORT + "Other = Entry\nMORE = (Other(),)\n"
        failed = self._failed(tmp_path, {"fake_domain/more.py": body})
        assert len(failed) == 1 and "imports Entry under another name" in failed[0], failed

    def test_another_modules_entry_passes(self, tmp_path: Path) -> None:
        body = "from scripts.roadmap import plan_schema\n\nONE = plan_schema.Entry()\n"
        assert self._failed(tmp_path, {"fake_domain/more.py": body}) == []

    def test_a_name_twice_in_one_manifest_fails(self, tmp_path: Path) -> None:
        body = self._IMPORT + self._ENTRY.format(name="validate_y", package="other").replace(
            "),)\n", '), Entry(name="validate_y", module="scripts.checks.other.validate_x"))\n'
        )
        failed = self._failed(tmp_path, {"other/_manifest.py": body}, self._two_domains())
        assert len(failed) == 1 and "is also declared in scripts/checks/other/_manifest.py" in failed[0], failed

    def test_an_entry_import_under_another_name_fails(self, tmp_path: Path) -> None:
        body = "from scripts.checks._schema import Entry as E\n\nMORE = (E(),)\n"
        failed = self._failed(tmp_path, {"fake_domain/more.py": body})
        assert len(failed) == 1 and "imports Entry under another name" in failed[0], failed

    def test_a_file_that_reads_entries_and_builds_none_passes(self, tmp_path: Path) -> None:
        assert (
            self._failed(tmp_path, {"reader.py": self._IMPORT + "def one(entry: Entry) -> str:\n    return entry.name\n"})
            == []
        )

    @pytest.mark.parametrize(
        ("table", "message"),
        [
            ("domains: {}\n", "['fake_domain']"),
            ("domains: {fake_domain: A subject., gone: No package.}\n", "['gone']"),
            ("domains: {fake_domain: ''}\n", "gives every check domain a subject"),
            ("", "gives every check domain a subject"),
            ("domains: {fake_domain: A subject., 1: A number.}\n", "[1]"),
        ],
    )
    def test_a_domain_table_that_differs_from_disk_fails(self, tmp_path: Path, table: str, message: str) -> None:
        contract = _VALID_CONTRACT.replace("domains:\n  fake_domain: What a test plants.\n", table)
        failed = self._failed(tmp_path, {}, contract)
        assert len(failed) == 1 and message in failed[0], failed


class TestNoManifestFilesFails:
    def test_no_manifest_files_found_fails(self, tmp_path: Path) -> None:
        (tmp_path / "scripts" / "checks").mkdir(parents=True)
        contracts_dir = tmp_path / "docs" / "contracts"
        contracts_dir.mkdir(parents=True)
        (contracts_dir / "check-manifest.yaml").write_text(_VALID_CONTRACT, encoding="utf-8")
        failed = _run(tmp_path)
        assert any("no scripts/checks/*/_manifest.py files found" in f for f in failed), failed


class TestManifestSyntaxErrorFails:
    def test_unparseable_manifest_fails(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, "def broken(:\n    pass\n")
        failed = _run(tmp_path)
        assert any("fake_domain/_manifest.py" in f for f in failed), failed


class TestContractFileFails:
    def test_missing_contract_file_fails(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / "scripts" / "checks" / "fake_domain"
        manifest_dir.mkdir(parents=True)
        (manifest_dir / "_manifest.py").write_text(_ENTRY_LITERAL, encoding="utf-8")
        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        failed = _run(tmp_path)
        assert any("check-manifest.yaml" in f for f in failed), failed

    def test_invalid_yaml_contract_fails(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text="contract: [unclosed\n")
        failed = _run(tmp_path)
        assert any("check-manifest.yaml" in f for f in failed), failed

    def test_contract_missing_declared_segment_tokens_key_fails(self, tmp_path: Path) -> None:
        contract = "contract:\n  id: check-manifest\namendment_log: []\n"
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text=contract)
        failed = _run(tmp_path)
        assert any("missing entry_grammar.declared_segment_tokens" in f for f in failed), failed

    def test_contract_not_a_mapping_fails(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text="- just\n- a\n- list\n")
        failed = _run(tmp_path)
        assert any("did not parse to a YAML mapping" in f for f in failed), failed


class TestContractReadErrorIsReportedDistinctly:
    """The contract-READ except branch (validate_check_manifests.py:112) must emit its own entry.

    Line 113 leaves contract_data=None, so line 126's "... did not parse to a YAML mapping."
    message keeps firing and by itself satisfies the `any("check-manifest.yaml" in f)` assertions
    of TestContractFileFails -- which is why neutering line 112 survives them. Per Decision 181
    point 3 the masking message is stripped by an EXACT suffix match first, and every assertion on
    what remains is POSITIVE (the except-branch message is present), never an absence claim.
    """

    @staticmethod
    def _read_errors(failed: list[str]) -> list[str]:
        return [f for f in failed if not f.endswith(" did not parse to a YAML mapping.")]

    def test_missing_contract_file_reports_the_read_error_distinctly(self, tmp_path: Path) -> None:
        manifest_dir = tmp_path / "scripts" / "checks" / "fake_domain"
        manifest_dir.mkdir(parents=True)
        (manifest_dir / "_manifest.py").write_text(_ENTRY_LITERAL, encoding="utf-8")
        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        read_errors = self._read_errors(_run(tmp_path))
        assert read_errors, "only the masking not-a-mapping message was emitted; the OSError branch is silent"
        assert any("check-manifest.yaml:" in f and "No such file or directory" in f for f in read_errors), read_errors

    def test_invalid_yaml_contract_reports_the_parse_error_distinctly(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL, contract_text="contract: [unclosed\n")
        read_errors = self._read_errors(_run(tmp_path))
        assert read_errors, "only the masking not-a-mapping message was emitted; the yaml.YAMLError branch is silent"
        assert any("check-manifest.yaml:" in f and "flow sequence" in f for f in read_errors), read_errors

    def test_filter_keeps_a_second_genuine_error(self, tmp_path: Path) -> None:
        """The suffix filter strips ONLY the not-a-mapping message: a genuine failure from another
        site (here the manifest-SyntaxError arm at :79) survives it alongside the read error."""
        manifest_dir = tmp_path / "scripts" / "checks" / "fake_domain"
        manifest_dir.mkdir(parents=True)
        (manifest_dir / "_manifest.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
        (tmp_path / "docs" / "contracts").mkdir(parents=True)
        read_errors = self._read_errors(_run(tmp_path))
        assert any("Check-manifest grammar:" in f and "fake_domain/_manifest.py" in f for f in read_errors), read_errors
        assert any("check-manifest.yaml:" in f for f in read_errors), read_errors


class TestScanSummaryLine:
    """The terminal PASS/FAIL summary is the check's only operator-visible verdict -- no
    incumbent test reads stdout, so the branch that selects it was unasserted."""

    def test_clean_tree_prints_the_pass_summary(self, tmp_path: Path, capsys) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL)
        assert _run(tmp_path) == []
        assert "PASS: 1 manifest(s) scanned." in capsys.readouterr().out

    def test_violating_tree_prints_the_fail_summary(self, tmp_path: Path, capsys) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL.replace("fake_domain.validate_x", "fake_domain.absent"))
        failed = _run(tmp_path)
        assert len(failed) == 1
        assert "FAIL: 1 violation(s)." in capsys.readouterr().out


_SCHEMA_TUPLES = 'CORE = ("a/**", "b/**")\n'


def _entry_src(fields: str, imports: str = "from scripts.checks._schema import Entry, CORE\n") -> str:
    return f"{imports}\nENTRIES = (Entry({fields}),)\n"


_BASE_FIELDS = 'name="validate_x", module="scripts.checks.fake_domain.validate_x", attr="validate_x"'


class TestTierFieldGrammar:
    def _failed(self, tmp_path: Path, body: str, marker: str = "") -> list[str]:
        _write_tree(tmp_path, body + marker)
        schema = tmp_path / "scripts" / "checks" / "_schema.py"
        schema.write_text(_SCHEMA_TUPLES, encoding="utf-8")
        return _run(tmp_path)

    def test_proven_splat_of_known_tuple_passes(self, tmp_path: Path) -> None:
        assert self._failed(tmp_path, _entry_src(_BASE_FIELDS + ", pre=True, pre_globs=(*CORE, 'c/**')")) == []

    def test_unknown_splat_on_brand_new_entry_fails(self, tmp_path: Path) -> None:
        failed = self._failed(tmp_path, _entry_src(_BASE_FIELDS + ", pre_globs=(*MISSING,)"))
        assert any("pre_globs" in f and "validate_x" in f for f in failed), failed

    def test_unresolvable_pre_globs_with_tier_demotion_marker_still_fails(self, tmp_path: Path) -> None:
        body = _entry_src(_BASE_FIELDS + ", pre_globs=(*MISSING,)")
        failed = self._failed(tmp_path, body, "# tier-demotion-approved: dec-501 narrowed on purpose\n")
        assert any("pre_globs" in f for f in failed), failed

    def test_non_literal_name_pre_product_coupled_and_full_segment_each_fail(self, tmp_path: Path) -> None:
        for field in ("name", "pre", "product_coupled", "full_segment"):
            tail = _BASE_FIELDS.replace('name="validate_x"', "name=N") if field == "name" else _BASE_FIELDS
            extra = "" if field == "name" else f", {field}=V"
            sub = tmp_path / field
            sub.mkdir()
            failed = self._failed(sub, _entry_src(tail + extra))
            assert any(f"`{field}=`" in f for f in failed), (field, failed)

    def test_positional_argument_and_double_star_keyword_fail(self, tmp_path: Path) -> None:
        positional = tmp_path / "pos"
        positional.mkdir()
        failed = self._failed(positional, _entry_src('"validate_x", ' + _BASE_FIELDS.split(", ", 1)[1]))
        assert any("positional" in f for f in failed), failed
        star = tmp_path / "star"
        star.mkdir()
        failed = self._failed(star, _entry_src(_BASE_FIELDS + ', **{"pre_globs": ()}'))
        assert any("`**`" in f for f in failed), failed


class TestManifestIsData:
    def test_code_beside_the_entries_fails(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL + "ENTRIES = ENTRIES[:0]\n")
        failed = _run(tmp_path)
        assert any("scripts/checks/fake_domain/_manifest.py: line 4: code beyond" in f for f in failed), failed
        assert any("single ENTRIES tuple" in f for f in failed), failed

    def test_code_inside_an_entry_fails(self, tmp_path: Path) -> None:
        _write_tree(tmp_path, _ENTRY_LITERAL.replace("Entry(name", 'Entry(owner="a".upper(), name'))
        failed = _run(tmp_path)
        assert any("scripts/checks/fake_domain/_manifest.py: line 3: code beyond" in f for f in failed), failed


class TestRolePatterns:
    _TABLE = (
        "roots: {project: project_root, runtime: runtime_root}\nroles:\n"
        "  log: {root: project, path: docs/LOG.md, required: true}\n"
        "  plans: {root: project, path: docs/plans/, required: true}\n"
        "  cache: {root: runtime, path: cache/, required: false}\n"
    )

    def _failed(self, tmp_path: Path, glob: str) -> list[str]:
        _write_tree(tmp_path, _ENTRY_LITERAL.replace('attr="validate_x"', f'pre=True, pre_globs=("{glob}",)'))
        table = tmp_path / "scripts" / "paths" / "roles.yaml"
        table.parent.mkdir(parents=True)
        table.write_text(self._TABLE, encoding="utf-8")
        return _run(tmp_path)

    @pytest.mark.parametrize("glob", ["role:log", "role:plans/**", "role:plans/PLAN-*.yaml"])
    def test_a_pattern_the_scanned_tree_resolves_passes(self, tmp_path: Path, glob: str) -> None:
        assert self._failed(tmp_path, glob) == []

    @pytest.mark.parametrize(
        ("glob", "reason"),
        [
            ("role:nowhere", "unknown role 'nowhere'"),
            ("role:log/**", "takes no tail"),
            ("role:plans", "needs a tail"),
            ("role:cache/**", "has no path in the project"),
        ],
    )
    def test_a_pattern_it_cannot_resolve_fails(self, tmp_path: Path, glob: str, reason: str) -> None:
        failed = self._failed(tmp_path, glob)
        assert len(failed) == 1 and "'validate_x'" in failed[0] and reason in failed[0]
