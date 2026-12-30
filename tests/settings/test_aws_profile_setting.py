"""The AWS profile name is a project setting (rec-6317 chain): value, precedence, row shape and the read copy."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

from scripts.settings import load
from scripts.settings.current_homes import load_current_homes
from scripts.settings.schema import load_schema
from tests.fixtures.project_root import fixture_project as fixture_project  # noqa: F401

REPO = Path(__file__).resolve().parents[2]
KEY = "clouds.aws.profile"


def _project_data() -> dict:
    return yaml.safe_load((REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_project_file_holds_the_profile_name(fixture_project: Path) -> None:  # noqa: F811
    _write(fixture_project / "ontheloop" / "project.yaml", (REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"))
    got = load(env={}, schema=load_schema(REPO)).get(KEY)
    assert isinstance(got.value, str) and got.value
    assert got.layer == "project_file"
    assert got.value == _project_data()["clouds"]["aws"]["profile"]


def test_clone_file_and_override_variable_beat_the_project_file(fixture_project: Path) -> None:  # noqa: F811
    schema = load_schema(REPO)
    _write(fixture_project / "ontheloop" / "project.yaml", "schema_version: 1\nclouds: {aws: {profile: from_project}}\n")
    _write(
        fixture_project / "ontheloop" / ".local" / "config.yaml", "schema_version: 1\nclouds: {aws: {profile: from_clone}}\n"
    )
    got = load(env={}, schema=schema).get(KEY)
    assert (got.value, got.layer) == ("from_clone", "clone_file")
    got = load(env={"OTL_AWS_PROFILE": "from_env"}, schema=schema).get(KEY)
    assert (got.value, got.layer) == ("from_env", "override_variable")


def test_profile_row_is_a_project_setting() -> None:
    row = load_schema(REPO).row_for_key(KEY)
    assert row is not None
    assert (row.kind, row.variable, row.homes["local"]) == ("project", "OTL_AWS_PROFILE", ("project_file",))
    contract = yaml.safe_load((REPO / "docs" / "contracts" / "project-configuration.yaml").read_text(encoding="utf-8"))
    raw = next(r for r in contract["settings"] if r["id"] == KEY)
    assert raw["exports"] == ["AWS_PROFILE"]


def _database_bindings(tree: ast.AST) -> set[int]:
    """The ids of string constants bound to a Glue database name, which only happens to equal the profile name."""
    exempt: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arguments):
            positional = [*node.posonlyargs, *node.args]
            pairs = [*zip(positional[::-1], node.defaults[::-1]), *zip(node.kwonlyargs, node.kw_defaults)]
            exempt += [value for arg, value in pairs if arg.arg == "database" and value is not None]
        elif isinstance(node, ast.keyword) and node.arg == "database":
            exempt.append(node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            if len(node.args) == 2 and isinstance(node.args[0], ast.Constant) and node.args[0].value == "database":
                exempt.append(node.args[1])
        elif isinstance(node, ast.BoolOp) and isinstance(node.values[0], ast.Name) and node.values[0].id == "database":
            exempt += node.values[1:]
    return {id(value) for value in exempt}


def test_no_profile_literal_outside_the_setting() -> None:
    name = _project_data()["clouds"]["aws"]["profile"]
    found: list[str] = []
    for path in sorted((REPO / "scripts").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        exempt = _database_bindings(tree)
        found += [
            f"{path.relative_to(REPO)}:{node.lineno}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and node.value == name and id(node) not in exempt
        ]
    assert not found, "read the profile through scripts.aws_profile.resolve_aws_profile:\n" + "\n".join(found)


def _checkout_profile(tmp_root: Path):
    """The setting as the checkout's project file alone gives it, so no clone file or variable changes the layer."""
    _write(tmp_root / "ontheloop" / "project.yaml", (REPO / "ontheloop" / "project.yaml").read_text(encoding="utf-8"))
    return load(tmp_root, env={}, schema=load_schema(REPO)).get(KEY)


def test_profile_row_resolved_through_the_loader(tmp_path: Path) -> None:
    got = _checkout_profile(tmp_path)
    entry = load_current_homes()[KEY]
    assert entry["status"] == "resolved"
    assert entry["current_home"] == Path(got.source).resolve().relative_to(tmp_path.resolve()).as_posix()
    assert got.layer == "project_file"
    assert got.value


def test_no_bash_reader_holds_the_profile_name(tmp_path: Path) -> None:
    name = re.escape(_checkout_profile(tmp_path).value)
    literal = re.compile(rf"(:-{name}\b|--profile[ =]+[\"']?{name}\b)")
    for rel in (".claude/hooks/session_start_aws.sh", "bin/sync-terraform-assets.sh"):
        assert not literal.search((REPO / rel).read_text(encoding="utf-8")), rel


def test_profile_row_names_the_one_module_that_reads_the_setting() -> None:
    contract = yaml.safe_load((REPO / "docs" / "contracts" / "project-configuration.yaml").read_text(encoding="utf-8"))
    row = next(r for r in contract["settings"] if r["id"] == KEY)
    holders = []
    for root in ("scripts", "src"):
        for path in (REPO / root).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if any(isinstance(node, ast.Constant) and node.value == KEY for node in ast.walk(tree)):
                holders.append(path.relative_to(REPO).as_posix())
    assert sorted(row["readers"]) == sorted(holders)
