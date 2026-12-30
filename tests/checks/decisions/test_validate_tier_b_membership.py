"""Mirror test for scripts/checks/decisions/validate_tier_b_membership.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import _common, registry
from scripts.checks.decisions import tier_b_membership as membership
from scripts.checks.decisions import validate_tier_b_membership as module
from scripts.checks.decisions.validate_tier_b_membership import FIX_THE_SOURCE, validate_tier_b_membership
from scripts.decisions.ids import load_id_grammar

_DOCUMENT = {
    "schema_version": 1,
    "decisions": [{"id": "otl-010", "via": ["check:a"], "optional": False}],
    "undeclared": ["check:z"],
}


@pytest.fixture
def tree(tmp_path, monkeypatch):
    target = tmp_path / membership.LIST_REL
    target.parent.mkdir(parents=True)
    target.write_text(membership.render(_DOCUMENT), encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(membership, "current", lambda: (_DOCUMENT, []))
    return target


def _run(base_text: str | None) -> list[str]:
    failed: list[str] = []
    validate_tier_b_membership(failed, base_text)
    return failed


def test_a_current_list_passes(tree) -> None:
    assert _run("undeclared: ['check:z', 'check:y']") == []


def test_a_stale_or_missing_list_fails_naming_the_command(tree) -> None:
    tree.write_text("decisions: []\n", encoding="utf-8")
    assert [membership.REGENERATE in line for line in _run("undeclared: ['check:z']")] == [True]
    tree.unlink()
    assert [membership.REGENERATE in line for line in _run("undeclared: ['check:z']")] == [True]


def test_a_newly_undeclared_shipping_check_fails(tree) -> None:
    assert _run("undeclared: []") == [
        "Tier B membership: check:z ships but does not declare what it enforces: add @enforces(..., why=...)"
    ]


@pytest.mark.parametrize("text", ["undeclared: 3", "- 1", "{", "other: 1"])
def test_an_unreadable_base_list_is_reported_not_failed(tree, text: str, capsys) -> None:
    assert _run(text) == []
    assert "comparison skipped" in capsys.readouterr().out


def test_no_base_or_an_absent_base_list_is_reported_not_failed(tree, monkeypatch, capsys) -> None:
    monkeypatch.setattr(_common, "status_diff_base", lambda: None)
    assert _run(None) == []
    monkeypatch.setattr(_common, "status_diff_base", lambda: "HEAD")
    monkeypatch.setattr(_common, "run", lambda *a, **k: type("R", (), {"returncode": 128, "stdout": ""})())
    assert _run(None) == []
    out = capsys.readouterr().out
    assert "no diff base" in out and "list absent at base" in out


def test_the_base_list_is_read_from_the_diff_base(tree, monkeypatch) -> None:
    shown = type("R", (), {"returncode": 0, "stdout": "undeclared: []\n"})()
    monkeypatch.setattr(_common, "status_diff_base", lambda: "abc123")
    monkeypatch.setattr(_common, "run", lambda args, **k: shown if args[2] == f"abc123:{membership.LIST_REL}" else None)
    assert [line.startswith("Tier B membership: check:z ships") for line in _run(None)] == [True]


def test_problems_and_unreadable_sources_fail(tree, monkeypatch) -> None:
    monkeypatch.setattr(membership, "current", lambda: (_DOCUMENT, ["check:a: broken"]))
    assert _run("undeclared: ['check:z']") == ["Tier B membership: check:a: broken"]


@pytest.mark.parametrize("missing", [membership.INCLUDE_REL, membership.INDEX_REL, membership.CORPUS_REL])
def test_an_unreadable_source_fails_by_name_and_declares_a_skip(tmp_path, monkeypatch, missing: str) -> None:
    for rel, text in [
        (membership.INCLUDE_REL, "include: []\n"),
        (membership.INDEX_REL, '{"decisions": []}'),
        (membership.CORPUS_REL, ""),
    ]:
        if rel != missing:
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(membership, "check_mechanisms", lambda table: [])
    monkeypatch.setattr(membership.release_table, "load", lambda: None)
    monkeypatch.setattr(membership, "load_id_grammar", load_id_grammar)
    skips: list[str] = []
    monkeypatch.setattr(registry, "skipped", skips.append)
    [failure] = _run(None)
    assert Path(missing).name in failure and failure.endswith(FIX_THE_SOURCE)
    assert len(skips) == 1


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    """A tree of modules: scripts/a*.py ships whole, scripts/s*.py ships in part, the rest stays home."""

    class _Row:
        def __init__(self, bucket: str, parts: frozenset[str] = frozenset()) -> None:
            self.bucket, self.parts = bucket, parts

    class _Table:
        def resolve(self, path: str) -> _Row | None:
            name = path.rpartition("/")[2]
            rows = {"a": _Row("ships"), "s": _Row("split", frozenset({"ships"})), "h": _Row("home")}
            return rows.get(name[0])

    monkeypatch.setattr(_common, "ROOT", tmp_path)
    monkeypatch.setattr(membership.release_table, "load", _Table)
    monkeypatch.setattr(membership, "shipping_buckets", lambda table: {"ships"})
    examined: list[int] = []
    monkeypatch.setattr(registry, "examined", lambda count, unit: examined.append(count))

    def run(files: dict[str, bytes | None]) -> tuple[list[str], int]:
        for rel, body in files.items():
            if body is not None:
                (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp_path / rel).write_bytes(body)
        monkeypatch.setattr(membership.release_table, "tracked_paths", lambda: list(files))
        failed: list[str] = []
        module.validate_decision_id_patterns(failed)
        return failed, examined.pop()

    return run


_PATTERN = b'import re\nX = re.compile(r"dec-(\\d+)")\n'


def test_a_shipping_modules_own_id_pattern_fails_by_line(shipped) -> None:
    failed, count = shipped(
        {
            "scripts/a.py": _PATTERN,
            "scripts/s.py": _PATTERN,
            "scripts/h.py": _PATTERN,
            "scripts/unlisted.py": _PATTERN,
            "scripts/a.md": _PATTERN,
            "scripts/a_deleted.py": None,
            "scripts/decisions/ids.py": _PATTERN,
        }
    )
    assert failed == [
        f"Decision id patterns: scripts/{name}.py:2 spells a dec id pattern; {module.READ_IT_THROUGH_THE_PARSER}"
        for name in "as"
    ]
    assert count == 2


def test_modules_without_a_pattern_pass(shipped, capsys) -> None:
    assert shipped({"scripts/a.py": b'X = "dec-162"\n', "scripts/a_plain.py": b"x = 1\n"}) == ([], 2)
    assert "PASS: 2 shipping modules" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("body", "reason"), [(b"dec = (\n", "SyntaxError"), (b"dec\xff\n", "UnicodeDecodeError"), (b"dec\0\n", "SyntaxError")]
)
def test_a_module_that_cannot_be_read_fails_by_name(shipped, body: bytes, reason: str) -> None:
    [failure], count = shipped({"scripts/a.py": body})
    assert failure == f"Decision id patterns: scripts/a.py cannot be read ({reason}); {FIX_THE_SOURCE}" and count == 1


def test_an_unreadable_release_table_fails_and_declares_a_skip(monkeypatch) -> None:
    def broken() -> None:
        raise ValueError("no rows")

    monkeypatch.setattr(membership.release_table, "load", broken)
    skips: list[str] = []
    monkeypatch.setattr(registry, "skipped", skips.append)
    failed: list[str] = []
    module.validate_decision_id_patterns(failed)
    assert skips == ["the shipping modules cannot be listed (ValueError: no rows)"]
    assert failed == [f"Decision id patterns: {skips[0]}; {FIX_THE_SOURCE}"]


def test_it_runs_in_both_tiers() -> None:
    for sequence in (registry.pre_sequence(), registry.full_sequence()):
        assert "validate_tier_b_membership" in {step.name for step in sequence if step.kind == "check"}


def test_the_id_pattern_check_runs_in_both_tiers() -> None:
    for sequence in (registry.pre_sequence(), registry.full_sequence()):
        assert "validate_decision_id_patterns" in {step.name for step in sequence if step.kind == "check"}


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        ('X = rf"dec-{zeros}(\\d+)"\n', [1]),
        ('"""dec-\\\\d+"""\n', []),
        ('X = rb"dec-\\d+"\n', [1]),
    ],
)
def test_an_f_string_and_bytes_are_read_and_a_docstring_is_not(source: str, lines: list[int]) -> None:
    assert module.id_patterns(source) == lines


@pytest.mark.parametrize("body", [b'X = r"[Dd]ec-\\d+"\n', b'X = r"DEC-\\d+"\n', b'X = r"(?i)Dec-\\d+"\n'])
def test_a_pattern_in_another_case_is_found_in_a_module(shipped, body: bytes) -> None:
    failed, _ = shipped({"scripts/a.py": body})
    assert [line.split(" spells")[0] for line in failed] == ["Decision id patterns: scripts/a.py:1"]
