"""validate_environment_reads (rec-6725, rec-6727): each rule on a small tree, and this repository's own list."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.contracts import _manifest, release_table
from scripts.checks.contracts import validate_environment_reads as module
from scripts.contracts_schema import ContractMeta
from scripts.decisions_md import decision_rels
from scripts.paths import role_rel
from tests.fixtures.environment_reads_decisions import DECISION

READS = """import os
A = os.environ.get('SUPPLIED')
B = os.environ['HANDED']
C = os.getenv('PENDING')
D = os.environ.get('OTL_ROW')
"""
MODULES = ("validate_environment_reads", "_environment_read_scan", "_workflow_name_scan")
DESCRIBED = """trees supplied_prefixes supplied_fact deploy_output process_handoff vendor_inputs pending one_run_override
workflow_trees setter_trees github_gating workflow_pending computed computed_reads not_seen"""
SETTINGS = {
    "settings": [
        {"id": "project.row", "kind": "project", "variable": "OTL_ROW", "exports": []},
        {"id": "a.token", "kind": "secret", "variable": "TOKEN"},
        {"id": "clouds.aws.profile", "kind": "machine", "variable": None, "exports": ["VENDOR", "EXPORTED"]},
    ]
}

_OPEN_OWNERS = module._open_owners


def _contract() -> dict[str, Any]:
    return {
        "contract": {"id": "environment-reads"},
        "amendment_log": [],
        "semantics": dict.fromkeys(DESCRIBED.split(), "x"),
        "trees": ["src/"],
        "supplied_prefixes": {"GITHUB_": "GitHub Actions"},
        "supplied_fact": {"SUPPLIED": "the operating system"},
        "deploy_output": {},
        "process_handoff": {"HANDED": "ci.yml"},
        "vendor_inputs": {},
        "pending": {"PENDING": "rec-1"},
        "computed": {},
        "computed_reads": {},
        "one_run_override": {},
        "workflow_trees": [".github/"],
        "setter_trees": [".github/", "terraform/"],
        "github_gating": {},
        "workflow_pending": {},
    }


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Callable[..., str]:
    monkeypatch.setattr(module, "_open_owners", lambda _root: {"T1.1", "T1.1:c1"})

    def _run(
        source: str = "",
        edit: Callable[[dict[str, Any]], None] | None = None,
        base: dict[str, Any] | str | None = None,
        text: str = "",
        reachable: bool = True,
        workflow: str = "",
        settings: str = yaml.safe_dump(SETTINGS),
    ) -> str:
        raw = _contract()
        if edit:
            edit(raw)
        files = {
            "src/a.py": READS + source,
            "ci.yml": "env:\n  HANDED: 1\n",
            "record.yaml": "FLAG, GATE and KEY are set by hand\n",
            ".github/w.yml": "env:\n  T: ${{ secrets.TOKEN }}\n" + workflow,
            "terraform/main.tf": "# sets nothing\n",
            "docs/DECISIONS.md": DECISION,
            module.CONTRACT_REL: yaml.safe_dump(raw) + text,
            module._SETTINGS_REL: settings,
        }
        for rel, body in files.items():
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text(body, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

        def read_base(rel: str) -> str | None:
            if rel == module.CONTRACT_REL:
                return base if base is None or isinstance(base, str) else yaml.safe_dump(base)
            return "settings: []" if reachable else None

        failed: list[str] = []
        capsys.readouterr()
        module.validate_environment_reads(failed, tmp_path, read_base)
        out = capsys.readouterr().out
        assert bool(failed) == ("FAIL" in out)
        return out

    return _run


def test_accepts_a_tree_whose_every_read_has_one_home(run: Callable[..., str]) -> None:
    assert "PASS: all 5 environment names have one home" in run()


def test_rejects_undeclared_environment_read(run: Callable[..., str]) -> None:
    out = run("E = os.environ.get('NEW_SWITCH')\n")
    assert "src/a.py:6 reads NEW_SWITCH, which has no home" in out
    assert out.count("FAIL") == 1


def test_a_settings_row_export_does_not_cover_a_read(run: Callable[..., str]) -> None:
    assert "reads EXPORTED, which has no home" in run("E = os.environ.get('EXPORTED')\n")


def test_a_vendor_input_needs_a_row_that_exports_it_and_a_clause(run: Callable[..., str]) -> None:
    read = "E = os.environ.get('VENDOR')\n"
    good = {"VENDOR": {"row": "clouds.aws.profile", "basis": "otl-224#c3"}}
    assert "PASS" in run(read, lambda c: c.update(vendor_inputs=good))
    bad = {"VENDOR": {"row": "project.row", "basis": "otl-9#c1"}}
    out = run(read, lambda c: c.update(vendor_inputs=bad))
    assert (
        "settings row project.row does not export it" in out
        and "basis otl-9#c1 is no clause (otl-N#cN) of an existing Decision" in out
    )


@pytest.mark.parametrize(
    "basis",
    [
        "otl-224#c4",
        "otl-224#c5",
        "otl-224",
        "dec-224#c3",
        "otl-225#c1",
        "otl-226#c1",
        "otl-227#c1",
        "otl-228#c1",
        "otl-229#c1",
        "otl-226#c1500",
        "Decision 224",
    ],
)
def test_a_missing_clause_fails(run: Callable[..., str], basis: str) -> None:
    rows = {"VENDOR": {"row": "clouds.aws.profile", "basis": basis}}
    out = run("E = os.environ.get('VENDOR')\n", lambda c: c.update(vendor_inputs=rows))
    assert f"basis {basis} is no clause (otl-N#cN) of an existing Decision" in out and out.count("FAIL") == 1


@pytest.mark.parametrize(
    ("basis", "found"),
    [
        ("otl-230#c1", False),
        ("otl-231#c1", False),
        ("otl-227#c1", False),
        ("otl-228#c1", False),
        ("otl-229#c1", False),
        ("otl-226#c1", True),
        ("otl-9#c1", True),
        ("otl-232#c1", True),
        ("otl-230", True),
        ("dec-230#c1", True),
    ],
)
def test_a_bold_led_decision_text_is_named_or_kept(run: Callable[..., str], basis: str, found: bool) -> None:
    rows = {"VENDOR": {"row": "clouds.aws.profile", "basis": basis}}
    out = run("E = os.environ.get('VENDOR')\n", lambda c: c.update(vendor_inputs=rows))
    assert f"basis {basis} is no clause (otl-N#cN) of an existing Decision" in out and out.count("FAIL") == 1
    number = basis.partition("-")[2].partition("#")[0]
    cause = (
        f"Decision: the check cannot find the text of Decision {number}, because that text opens in bold, follows a bold"
        " Decision inside a sentence, or repeats words of an earlier section"
    )
    assert (cause in out) if not found else ("cannot find the text" not in out)


def test_a_supplied_prefix_covers_its_names(run: Callable[..., str]) -> None:
    assert "PASS" in run("E = os.environ.get('GITHUB_SHA')\n")


def test_rejects_a_name_with_two_homes(run: Callable[..., str]) -> None:
    assert "SUPPLIED has more than one home" in run(edit=lambda c: c["pending"].update(SUPPLIED="rec-1"))
    assert "OTL_ROW has more than one home" in run(edit=lambda c: c["supplied_fact"].update(OTL_ROW="x"))
    assert "duplicate key 'pending'" in run(text="pending: {}\n")


def test_rejects_a_row_nothing_reads(run: Callable[..., str]) -> None:
    assert "GONE is listed and nothing reads it" in run(edit=lambda c: c["supplied_fact"].update(GONE="x"))


@pytest.mark.parametrize("section", ["process_handoff", "deploy_output"])
def test_rejects_a_setter_that_never_names_the_variable(run: Callable[..., str], section: str) -> None:
    def edit(raw: dict[str, Any]) -> None:
        del raw["process_handoff"]["HANDED"]
        raw[section]["HANDED"] = "src/b.yml"

    assert "HANDED: src/b.yml is absent or never names it" in run(edit=edit)


def test_a_setter_naming_only_a_longer_variable_is_rejected(run: Callable[..., str]) -> None:
    out = run("E = os.environ.get('HAND')\n", lambda c: c["process_handoff"].update(HAND="ci.yml"))
    assert "HAND: ci.yml is absent or never names it" in out


def test_pending_only_shrinks_and_names_an_owner(run: Callable[..., str]) -> None:
    assert "PASS" in run(base={"pending": {"PENDING": "rec-1", "OLD": "rec-2"}})
    assert "pending PENDING is new" in run(base={"pending": {}})
    assert "PASS" in run(edit=lambda c: c["pending"].update(PENDING="T1.1:c1"))
    assert "owner T9.9 is no rec and no open roadmap item" in run(edit=lambda c: c["pending"].update(PENDING="T9.9"))


def test_a_closed_roadmap_item_or_a_met_criterion_owns_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def item(ident: str, status: str) -> SimpleNamespace:
        criteria = [SimpleNamespace(id="c1", status="open"), SimpleNamespace(id="c2", status="met")]
        return SimpleNamespace(id=ident, status=status, exit_criteria=criteria)

    roadmap = SimpleNamespace(tier_items=[item("T1.1", "in_progress"), item("T1.2", "complete")])
    monkeypatch.setattr(module, "load_roadmap", lambda _path: roadmap)
    assert module._open_owners(tmp_path) == {"T1.1", "T1.1:c1"}


def test_a_deferred_item_owns_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    criteria = [SimpleNamespace(id="c1", status="open")]
    states = ("not_started", "deferred_post_mvp", "reserved")
    items = [SimpleNamespace(id=f"T1.{n}", status=s, exit_criteria=criteria) for n, s in enumerate(states)]
    monkeypatch.setattr(module, "load_roadmap", lambda _path: SimpleNamespace(tier_items=items))
    assert module._open_owners(tmp_path) == {"T1.0", "T1.0:c1"}


def test_an_unreachable_base_says_so_and_a_new_file_does_not(run: Callable[..., str]) -> None:
    assert "SKIP (pending only shrinks): origin/main unreachable" in run(reachable=False)
    assert "SKIP" not in run()


def test_a_computed_read_needs_a_row_and_its_names_need_homes(run: Callable[..., str]) -> None:
    source = "def pick(key):\n    return os.environ.get(key)\n"
    assert "add src/a.py::pick to computed" in run(source)
    assert "PASS" in run(source, lambda c: c["computed"].update({"src/a.py::pick": ["SUPPLIED"]}))
    out = run(source, lambda c: c["computed"].update({"src/a.py::pick": "The caller names it."}))
    assert "PASS" in out and "1 computed rows list no name" in out
    out = run(source, lambda c: c["computed"].update({"src/a.py::pick": ["OTHER"], "src/a.py::gone": "x"}))
    assert "reads OTHER, which has no home" in out and "computed row src/a.py::gone has no such read" in out


def test_a_new_unresolved_read_in_a_listed_function_fails(run: Callable[..., str]) -> None:
    source = "def pick(key):\n    return os.environ.get(key)\n"
    more = source.replace("(key)\n", "(key) or os.environ.get(key + 'S') or os.getenv(key)\n")

    def row(reads: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
        return lambda c: c.update(computed={"src/a.py::pick": "The caller names it."}, computed_reads=reads)

    assert "PASS" in run(source, row({}))
    assert "src/a.py::pick makes 3 reads the check cannot resolve and its row covers 1" in run(more, row({}))
    assert "PASS" in run(more, row({"src/a.py::pick": 3}))
    assert "makes 1 reads the check cannot resolve and its row covers 3" in run(source, row({"src/a.py::pick": 3}))
    assert "computed_reads src/a.py::gone is no computed row" in run(source, row({"src/a.py::gone": 2}))
    assert "is not readable" in run(source, row({"src/a.py::pick": 1}))


def test_a_listed_name_the_file_never_writes_fails(run: Callable[..., str]) -> None:
    source = "def pick(key):\n    return os.environ.get(key)\n"
    listed = {"src/a.py::pick": ["SUPPLIED", "GITHUB_SHA"]}
    out = run(source, lambda c: c.update(computed=listed))
    assert "computed row src/a.py::pick lists GITHUB_SHA, which its file never names" in out and out.count("FAIL") == 1
    assert "PASS" in run(source + "    # one of GITHUB_SHA\n", lambda c: c.update(computed=listed))


def test_a_duplicate_settings_key_fails_closed(run: Callable[..., str]) -> None:
    out = run(settings=yaml.safe_dump(SETTINGS) + "settings: []\n")
    assert f"FAIL: {module._SETTINGS_REL}: cannot parse" in out and "duplicate key 'settings'" in out


@pytest.mark.parametrize("settings", ["", "[]", "settings: []", "settings: [x]", "settings: [{id: a}]", "settings: {a: b}"])
def test_a_malformed_settings_file_fails_closed_and_is_named(run: Callable[..., str], settings: str) -> None:
    out = run(settings=settings)
    assert f"FAIL: {module._SETTINGS_REL} is not readable" in out and out.count("FAIL") == 1


def test_missing_files_fail_closed_and_are_both_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failed: list[str] = []
    module.validate_environment_reads(failed, tmp_path, lambda _rel: None)
    out = capsys.readouterr().out
    assert failed and all(f"FAIL: {rel} is not readable" in out for rel in (module.CONTRACT_REL, module._SETTINGS_REL))


def test_an_unreadable_roadmap_is_named(run: Callable[..., str], monkeypatch: pytest.MonkeyPatch) -> None:
    def unreadable(_root: Path) -> set[str]:
        raise ValueError("bad item")

    monkeypatch.setattr(module, "_open_owners", unreadable)
    out = run()
    assert "ROADMAP-PLATFORM.yaml is not readable, so no pending owner can be checked: bad item" in out
    assert out.count("FAIL") == 1


@pytest.mark.parametrize("body", [None, "", "[]", "tier_items: [\n", "tier_items: [x]\n"])
def test_a_bad_roadmap_file_is_named_and_vendor_rows_still_judged(
    run: Callable[..., str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str | None
) -> None:
    monkeypatch.setattr(module, "_open_owners", _OPEN_OWNERS)
    if body is not None:
        (roadmap := tmp_path / role_rel("roadmap")).parent.mkdir(parents=True)
        roadmap.write_text(body, encoding="utf-8")
    rows = {"VENDOR": {"row": "project.row", "basis": "otl-9#c1"}}
    out = run("E = os.environ.get('VENDOR')\n", lambda c: c.update(vendor_inputs=rows))
    assert "ROADMAP-PLATFORM.yaml is not readable, so no pending owner can be checked: " in out
    assert "settings row project.row does not export it" in out and "basis otl-9#c1 is no clause" in out
    assert out.count("FAIL") == 3


@pytest.mark.parametrize(
    "rel",
    [
        "src/a.py",
        ".github/w.yml",
        "terraform/main.tf",
        "ci.yml",
        "docs/DECISIONS.md",
        module.CONTRACT_REL,
        module._SETTINGS_REL,
    ],
)
def test_every_unreadable_input_is_named_not_raised(
    run: Callable[..., str], monkeypatch: pytest.MonkeyPatch, rel: str
) -> None:
    read = Path.read_text

    def refuse(path: Path, *args: Any, **kwargs: Any) -> str:
        if path.as_posix().endswith(rel):
            raise PermissionError(13, "Permission denied")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refuse)
    rows = {"VENDOR": {"row": "project.row", "basis": "otl-224#c3"}}
    out = run("E = os.environ.get('VENDOR')\n", lambda c: c.update(vendor_inputs=rows))
    assert [rel in line for line in out.splitlines() if "is not readable" in line] == [True]
    judged = rel not in (module.CONTRACT_REL, module._SETTINGS_REL)
    assert ("settings row project.row does not export it" in out) == judged


def test_a_decision_file_that_is_not_utf8_is_named(run: Callable[..., str], tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / decision_rels()[1]).write_bytes(b"\xff")
    out = run()
    assert f"{decision_rels()[1]} is not UTF-8" in out and out.count("FAIL") == 1


def test_an_unreadable_file_list_is_named_and_nothing_is_judged(
    run: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_root: Path) -> list[str]:
        raise ValueError("git ls-files failed")

    monkeypatch.setattr(module, "tracked_paths", refuse)
    out = run()
    assert "the list of tracked files is not readable: git ls-files failed" in out and out.count("FAIL") == 1


def test_a_base_that_cannot_be_fetched_is_named(run: Callable[..., str], tmp_path: Path) -> None:
    def refuse(_rel: str) -> str:
        raise FileNotFoundError(2, "No such file or directory", "git")

    run()
    findings, _count, _unlisted = module.findings_for(tmp_path, refuse)
    assert [f for f in findings if f.startswith(f"origin/main's {module.CONTRACT_REL} is not readable")] == findings


def test_an_unreadable_settings_probe_names_the_settings_file(
    run: Callable[..., str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse_settings(rel: str) -> None:
        if rel == module._SETTINGS_REL:
            raise PermissionError(13, "Permission denied")

    run()
    findings, _count, _unlisted = module.findings_for(tmp_path, refuse_settings)
    assert findings == [f"origin/main's {module._SETTINGS_REL} is not readable: [Errno 13] Permission denied"]
    assert "SKIP" not in capsys.readouterr().out


def test_an_unreadable_file_of_a_computed_row_outside_the_trees_is_named(
    run: Callable[..., str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    read = Path.read_text

    def refuse(path: Path, *args: Any, **kwargs: Any) -> str:
        if path.name == "far.py":
            raise PermissionError(13, "Permission denied")
        return read(path, *args, **kwargs)

    (tmp_path / "far.py").touch()
    monkeypatch.setattr(Path, "read_text", refuse)
    assert "FAIL: far.py is not readable" in run(edit=lambda c: c["computed"].update({"far.py::pick": ["SUPPLIED"]}))


@pytest.mark.parametrize(
    ("base", "why"),
    [
        ("pending: [\n", ": cannot parse"),
        ("", " is not readable"),
        ("[]", " is not readable"),
        ("pending: [PENDING]", " is not readable"),
        ("workflow_pending: 1", " is not readable"),
    ],
)
def test_an_unreadable_base_is_named(run: Callable[..., str], base: str, why: str) -> None:
    out = run(base=base)
    assert f"FAIL: origin/main's {module.CONTRACT_REL}{why}" in out and out.count("FAIL") == 1


def test_rejects_an_empty_tree_and_a_file_that_does_not_parse(run: Callable[..., str]) -> None:
    assert "tree lib/ holds no Python file" in run(edit=lambda c: c["trees"].append("lib/"))
    assert "names the environment and does not parse" in run("def broken(:\n")


def test_a_prefixed_name_with_its_own_row_has_two_homes(run: Callable[..., str]) -> None:
    out = run("E = os.environ.get('GITHUB_SHA')\n", lambda c: c["supplied_fact"].update(GITHUB_SHA="x"))
    assert "GITHUB_SHA has more than one home" in out


def test_a_source_that_is_not_utf8_is_named(run: Callable[..., str], tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src/latin.py").write_bytes(b"# \xff\n")
    assert "src/latin.py is not UTF-8" in run()


@pytest.mark.parametrize(
    "change",
    [
        {"notes": "x"},
        {"contract": {"id": "environment-reads", "owner": "x"}},
        {"semantics": {"trees": "x"}},
        {"trees": []},
        {"trees": "src/"},
        {"supplied_prefixes": {"": "anything"}},
        {"supplied_prefixes": {"G": "anything"}},
        {"supplied_fact": {"SUPPLIED": " "}},
        {"supplied_fact": ["SUPPLIED"]},
        {"pending": {"PENDING": None}},
        {"computed": {"src/a.py::pick": []}},
        {"vendor_inputs": {"VENDOR": "clouds.aws.profile"}},
    ],
)
def test_a_malformed_contract_fails_closed(run: Callable[..., str], change: dict[str, Any]) -> None:
    assert "is not readable" in run(edit=lambda c: c.update(change))


@pytest.mark.parametrize("key", sorted(f.alias or n for n, f in ContractMeta.model_fields.items()))
def test_envelope_keys_follow_contract_meta(run: Callable[..., str], key: str) -> None:
    assert "PASS" in run(edit=lambda c: c["contract"].update({key: "x"}))
    out = run(edit=lambda c: c["contract"].update({key: "x", "owner": "x"}))
    assert "contract holds a key the shared envelope lacks: owner" in out


def test_semantics_describes_no_other_key(run: Callable[..., str]) -> None:
    assert "semantics describes every key and no other: old_key" in run(edit=lambda c: c["semantics"].update(old_key="x"))


def test_a_missing_key_or_bad_yaml_fails_closed(run: Callable[..., str]) -> None:
    assert "is not readable" in run(edit=lambda c: c.pop("pending"))
    assert "cannot parse" in run(text="pending: [\n")


@pytest.mark.parametrize("read", ["secrets.NEW", "vars.NEW", "secrets['NEW']"])
def test_rejects_undeclared_workflow_secret_or_variable(run: Callable[..., str], read: str) -> None:
    out = run(workflow=f"  N: ${{{{ {read} }}}}\n")
    assert f".github/w.yml:3 reads {'vars' if 'vars' in read else 'secrets'}.NEW, which has no home" in out
    assert out.count("FAIL") == 1


@pytest.mark.parametrize("read", ["secrets.OTL_ROW", "secrets.GITHUB_NEW", "secrets.HANDED", "secrets.SUPPLIED", "vars.TOKEN"])
def test_a_home_of_another_kind_covers_no_workflow_name(run: Callable[..., str], read: str) -> None:
    assert f"reads {read}, which has no home" in run(workflow=f"  N: ${{{{ {read} }}}}\n")


def test_a_workflow_class_names_who_sets_it_outside_github(run: Callable[..., str]) -> None:
    read = "  F: ${{ vars.FLAG }}\n  G: ${{ vars.GATE }}\n  K: ${{ secrets.KEY }}\n"

    def edit(by: str) -> Callable[[dict[str, Any]], None]:
        return lambda c: c.update(
            deploy_output={"FLAG": by, "KEY": {"file": "ci.yml", "written_as": "HANDED"}}, github_gating={"GATE": by}
        )

    assert "PASS" in run(edit=edit("record.yaml"), workflow=read)
    out = run(edit=edit(".github/w.yml"), workflow=read)
    assert "FLAG: .github/w.yml reads it, so it cannot be what sets it" in out and "GATE: .github/w.yml reads it" in out
    assert "KEY: ci.yml is absent or never names HANDE" in run(
        edit=lambda c: c.update(deploy_output={"KEY": {"file": "ci.yml", "written_as": "HANDE"}}),
        workflow="  K: ${{ secrets.KEY }}\n",
    )
    assert "GATE: src/a.py is absent or never names it" in run(edit=edit("src/a.py"), workflow=read)


def test_a_workflow_row_is_read_and_has_one_home(run: Callable[..., str]) -> None:
    out = run(edit=lambda c: c.update(github_gating={"GATE": "record.yaml"}, workflow_pending={"TOKEN": "rec-1"}))
    assert "GATE is listed and no workflow reads it" in out and "TOKEN has more than one home" in out
    assert "tree none/ holds no workflow file" in run(edit=lambda c: c["workflow_trees"].append("none/"))


@pytest.mark.parametrize("section", ["github_gating", "workflow_pending"])
def test_name_read_by_python_and_gating_workflow_has_one_home(run: Callable[..., str], section: str) -> None:
    source, read = "E = os.environ['GATE']\n", "  G: ${{ vars.GATE }}\n"
    base = {"pending": {"PENDING": "rec-1", "GATE": "rec-1"}, "workflow_pending": {"GATE": "rec-1"}}

    def edit(raw: dict[str, Any], second: bool = False) -> None:
        raw[section]["GATE"] = "record.yaml" if section == "github_gating" else "rec-1"
        raw["pending"].update({"GATE": "rec-1"} if second else {})

    assert "PASS: all 6 environment names" in run(source, edit, base, workflow=read)
    assert "src/a.py:6 reads GATE, which has no home" in run(source, workflow=read)
    out = run(source, edit, base)
    assert "GATE is listed and no workflow reads it" in out and out.count("FAIL") == 1
    out = run(source, lambda raw: edit(raw, second=True), base, workflow=read)
    assert "GATE has more than one home" in out and out.count("FAIL") == 1


@pytest.mark.parametrize("home", ["pending", "supplied_fact", "one_run_override"])
def test_a_workflow_row_with_a_second_home_fails(run: Callable[..., str], home: str) -> None:
    read = "  L: ${{ vars.PENDING }}\n"

    def edit(raw: dict[str, Any]) -> None:
        raw["pending"].pop("PENDING")
        raw[home]["PENDING"] = "rec-1"
        raw["workflow_pending"]["PENDING"] = "rec-1"

    assert "PENDING has more than one home" in run(edit=edit, workflow=read)


def test_a_workflow_row_that_a_project_row_also_holds_fails(run: Callable[..., str]) -> None:
    out = run(edit=lambda c: c["workflow_pending"].update(OTL_ROW="rec-1"), workflow="  L: ${{ vars.OTL_ROW }}\n")
    assert "OTL_ROW has more than one home" in out


def test_a_setter_tree_with_no_file_fails(run: Callable[..., str]) -> None:
    assert "tree nosuch/ holds no file" in run(edit=lambda c: c["setter_trees"].append("nosuch/"))


def test_only_a_deploy_output_row_is_kept_by_a_workflow_read(run: Callable[..., str]) -> None:
    read = "  L: ${{ secrets.GONE }}\n"
    assert "GONE is listed and nothing reads it" not in run(
        edit=lambda c: c["deploy_output"].update(GONE="record.yaml"), workflow=read
    )
    for section in ("supplied_fact", "pending", "process_handoff"):
        out = run(edit=lambda c: c[section].update(GONE="rec-1"), workflow=read)
        assert "GONE is listed and nothing reads it" in out


def test_workflow_pending_only_shrinks_and_names_an_owner(run: Callable[..., str]) -> None:
    read, pending = "  L: ${{ vars.LATER }}\n", {"PENDING": "rec-1"}

    def edit(owner: str) -> Callable[[dict[str, Any]], None]:
        return lambda c: c.update(workflow_pending={"LATER": owner})

    assert "PASS" in run(edit=edit("rec-1"), workflow=read, base={"pending": pending})
    base = {"pending": pending, "workflow_pending": {}}
    assert "workflow_pending LATER is new" in run(edit=edit("rec-1"), workflow=read, base=base)
    assert "PASS" in run(edit=edit("rec-1"), workflow=read, base={"pending": pending, "workflow_pending": {"LATER": "rec-2"}})
    assert "owner T9.9 is no rec" in run(edit=edit("T9.9"), workflow=read)


def test_a_one_run_override_only_shrinks_and_is_set_nowhere(run: Callable[..., str]) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["one_run_override"] = {"PENDING": raw["pending"].pop("PENDING") and "the default"}

    assert "PASS" in run(edit=edit, base={"pending": {"PENDING": "rec-1"}})
    assert "PASS" in run(edit=edit, base={"one_run_override": {"PENDING": "the default"}})
    assert "one_run_override PENDING is new" in run(edit=edit, base={"pending": {}})
    assert "pending PENDING is new" in run(base={"one_run_override": {"PENDING": "the default"}})
    assert "one_run_override PENDING: .github/w.yml names it" in run(edit=edit, workflow="  PENDING: 1\n")


def test_an_override_name_set_in_a_lambda_deploy_config_is_refused(run: Callable[..., str], tmp_path: Path) -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["one_run_override"] = {"PENDING": raw["pending"].pop("PENDING") and "the default"}
        raw["setter_trees"].append("src/lambdas/*/deploy_config.json")

    assert "tree src/lambdas/*/deploy_config.json holds no file" in run(edit=edit)
    config = tmp_path / "src/lambdas/reader/deploy_config.json"
    config.parent.mkdir(parents=True)
    config.write_text("{}", encoding="utf-8")
    (config.parent / "handler.py").write_text("NAME = 'PENDING'\n", encoding="utf-8")
    assert "PASS" in run(edit=edit)
    config.write_text('{"environment": {"PENDING": "1"}}', encoding="utf-8")
    assert "one_run_override PENDING: src/lambdas/reader/deploy_config.json names it" in run(edit=edit)
    config.write_text("{}", encoding="utf-8")
    (tmp_path / "terraform/env.tf").write_text("PENDING = 1\n", encoding="utf-8")
    assert "one_run_override PENDING: terraform/env.tf names it" in run(edit=edit)


def test_every_file_that_sets_a_deployed_environment_is_under_a_setter_tree() -> None:
    """The files looked for are the Lambda deploy configs and the Dockerfiles; no other kind is."""
    root = module._common.ROOT
    trees = yaml.safe_load((root / module.CONTRACT_REL).read_text(encoding="utf-8"))["setter_trees"]
    setters = [p for p in release_table.tracked_paths() if Path(p).name in ("deploy_config.json", "Dockerfile")]
    assert setters and [p for p in setters if not any(module._under(t, p) for t in trees)] == []


@pytest.mark.parametrize("by", ["./.github/w.yml", "terraform/../.github/w.yml", module.CONTRACT_REL])
def test_dot_slash_github_setter_path_fails(run: Callable[..., str], by: str) -> None:
    out = run(edit=lambda c: c["github_gating"].update(GATE=by), workflow="  G: ${{ vars.GATE }}\n")
    assert f"GATE: {by} proves nothing" in out and out.count("FAIL") == 1


def test_a_row_naming_the_contract_says_so(run: Callable[..., str]) -> None:
    out = run(edit=lambda c: c["process_handoff"].update(HANDED=module.CONTRACT_REL))
    assert f"HANDED: {module.CONTRACT_REL} proves nothing: it is this contract, so name the file that sets it" in out
    assert out.count("FAIL") == 1


@pytest.mark.parametrize("rel", [module.CONTRACT_REL, *(f"scripts/checks/contracts/{n}.py" for n in MODULES)])
def test_the_new_files_stay_out_of_the_release(rel: str) -> None:
    row = release_table.load().resolve(rel)
    assert row is not None and row.bucket == "repository_only"


def test_this_repository_passes_in_both_tiers() -> None:
    failed: list[str] = []
    module.validate_environment_reads(failed)
    assert failed == []
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_environment_reads")
    assert entry.pre and not entry.pre_globs and entry.full_segment == "full_after_lint"
    assert registry.resolve(entry.name) is module.validate_environment_reads
