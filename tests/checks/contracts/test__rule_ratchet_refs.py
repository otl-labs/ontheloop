"""_rule_ratchet over $ref fields: a rule change is matched with the amendment row written in the field's target."""

from __future__ import annotations

import builtins
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks.contracts import _rule_ratchet as ratchet
from scripts.ops_portal import source_registry
from scripts.paths import current
from tests.fixtures.source_registry import write_registry

_REF = "sibling.yaml#/contract/fields/status"
_ROW = {
    "date": "2026-10-15",
    "change_class": "accepted_values_narrow",
    "semantic_break": True,
    "migration_story": "closed retired; census: 0 violators (2026-10-15)",
}


def _materialise(root: Path, values: list[str], log: list[dict[str, Any]], ref: str = _REF) -> Path:
    contracts = root / "docs" / "contracts"
    contracts.mkdir(parents=True)
    table = {"governance": {"table_class": "SCD2"}, "fields": {"status": {"$ref": ref}}}
    target = {
        "fields": {
            "status": {"type": "str", "dq_intent": {"accepted_values": {"values": values}}, "amendment_log": log},
        }
    }
    (contracts / "ops_demo.yaml").write_text(yaml.safe_dump(table), encoding="utf-8")
    (contracts / "sibling.yaml").write_text(yaml.safe_dump(target), encoding="utf-8")
    lineage = {"allowed_values": {"registry_roles": list(source_registry.ROLES), "key": "canonical_id"}}
    (contracts / "source-lineage.yaml").write_text(yaml.safe_dump(lineage), encoding="utf-8")
    write_registry(root, [{"canonical_id": "alpha"}])
    fs = root / ratchet.field_semantics_rel()
    fs.parent.mkdir(parents=True)
    fs.write_text(yaml.safe_dump({"ops_tables": {"ops_demo": {}}}), encoding="utf-8")
    return root


def _narrowed(tmp_path: Path, log: list[dict[str, Any]]) -> list[str]:
    base = _materialise(tmp_path / "base", ["open", "closed"], [])
    head = _materialise(tmp_path / "head", ["open"], log)
    return ratchet.ratchet_errors(base, head)


def test_narrowing_with_its_row_in_the_ref_target_passes(tmp_path: Path) -> None:
    assert _narrowed(tmp_path, [_ROW]) == []


def test_narrowing_without_a_row_in_the_ref_target_fails(tmp_path: Path) -> None:
    errors = _narrowed(tmp_path, [])

    assert len(errors) == 1
    assert "lost value(s) ['closed']" in errors[0]


@pytest.mark.parametrize("ref", ["absent.yaml#/contract/fields/status", "sibling.yaml#/contract/fields/absent"])
def test_an_unreadable_target_adds_no_rows(tmp_path: Path, ref: str) -> None:
    root = _materialise(tmp_path, ["open"], [_ROW], ref=ref)

    assert ratchet._target_amendments(root / "docs" / "contracts", ref) == []


def test_amendment_rows_cost_one_read_per_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Three more columns on one $ref target add no read of it for their amendment rows (rec-6704)."""
    root = _materialise(tmp_path, ["open"], [_ROW])
    contracts = root / "docs" / "contracts"
    fields = {name: {"$ref": _REF} for name in ("a", "b", "c", "d")}
    (contracts / "ops_demo.yaml").write_text(yaml.safe_dump({"fields": fields}), encoding="utf-8")
    monkeypatch.setattr(ratchet.contract_rules, "read_intents", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(ratchet.contract_rules, "declared_rules", lambda *_args, **_kwargs: ())
    reads: list[str] = []
    real = ratchet.contract_rules.load_yaml
    monkeypatch.setattr(ratchet.contract_rules, "load_yaml", lambda path: reads.append(path.name) or real(path))

    assert ratchet.view_of(root, "ops_demo").amendments == dict.fromkeys(fields, [_ROW])
    assert reads.count("sibling.yaml") == 1


@pytest.mark.parametrize(
    ("changed", "views", "message"),
    [
        (None, 1, None),
        ("target", 2, "lost value(s) ['closed']"),
        ("contract", 2, "was removed"),
        ("registry", 2, "was removed from the source registry"),
    ],
)
def test_only_an_unchanged_table_shares_one_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str | None, views: int, message: str | None
) -> None:
    """A table is viewed once only when its contract, every $ref target and the source registry hold the same bytes on
    both sides; a change to any one of them is still read and judged."""
    roots = [_materialise(tmp_path / side, ["open", "closed"], []) for side in ("base", "head")]
    for root in roots:
        registry = root / source_registry.part_rels()[0]
        registry.parent.mkdir(parents=True, exist_ok=True)
        registry.write_text(
            yaml.safe_dump({"entries": [{"canonical_id": "kept"}, {"canonical_id": "gone"}]}), encoding="utf-8"
        )
    head_contracts = roots[1] / "docs" / "contracts"
    if changed == "target":
        target = {"fields": {"status": {"dq_intent": {"accepted_values": {"values": ["open"]}}}}}
        (head_contracts / "sibling.yaml").write_text(yaml.safe_dump(target), encoding="utf-8")
    elif changed == "contract":
        (head_contracts / "ops_demo.yaml").write_text(yaml.safe_dump({"fields": {"status": {}}}), encoding="utf-8")
    elif changed == "registry":
        kept = yaml.safe_dump({"entries": [{"canonical_id": "kept"}]})
        (roots[1] / source_registry.part_rels()[0]).write_text(kept, encoding="utf-8")
    seen: list[Path] = []
    real = ratchet.view_of
    monkeypatch.setattr(ratchet, "view_of", lambda root, table: seen.append(root) or real(root, table))

    errors = ratchet.ratchet_errors(*roots)

    assert len(seen) == views
    assert errors == [] if message is None else len(errors) == 1 and message in errors[0], errors


def test_a_view_is_not_shared_past_the_registry_the_target_names_or_an_unreadable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roots = [_materialise(tmp_path / side, ["open"], []) for side in ("base", "head")]
    named = "config/elsewhere.yaml"
    lineage = {"allowed_values": {"registry": named, "key": "canonical_id"}, "fields": {"registry_key": {}}}
    for root, key in zip(roots, ("kept", "renamed"), strict=True):
        for rel, doc in {
            named: {"entries": [{"canonical_id": key}]},
            "docs/contracts/source-lineage.yaml": lineage,
            "docs/contracts/ops_demo.yaml": {"fields": {"source": {"$ref": "source-lineage.yaml#/fields/registry_key"}}},
        }.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(doc), encoding="utf-8")

    assert not ratchet._same_inputs(*roots, "ops_demo")
    (roots[1] / named).write_bytes((roots[0] / named).read_bytes())
    assert ratchet._same_inputs(*roots, "ops_demo")

    def unreadable(path: Path) -> bytes:
        raise PermissionError(path)

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    assert not ratchet._same_inputs(*roots, "ops_demo")


def _reads(head: Path, table: str, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Every file under head that view_of opens or probes for the table, present or not."""
    seen: set[Path] = set()

    def recording(real: Any) -> Any:
        return lambda path, *args, **kwargs: seen.add(Path(str(path))) or real(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        for owner, name in ((Path, "open"), (Path, "stat"), (builtins, "open")):
            patch.setattr(owner, name, recording(getattr(owner, name)))
        ratchet.view_of(head, table)
    return {path.relative_to(head).as_posix() for path in seen if path.is_relative_to(head) and not path.is_dir()}


def _uncompared(head: Path, base: Path, table: str, reads: set[str]) -> set[str]:
    """The reads that can differ between the two trees while _same_inputs still calls them the same."""
    for rel in filter(lambda rel: (head / rel).is_file(), {*reads, *source_registry.part_rels()}):
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_bytes((head / rel).read_bytes())
    assert ratchet._same_inputs(base, head, table), f"{table}: identical trees must share one view"
    missed: set[str] = set()
    for rel in reads:
        copy = base / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        before = copy.read_bytes() if copy.is_file() else b""
        copy.write_bytes(before + b"# changed\n")
        if ratchet._same_inputs(base, head, table):
            missed.add(rel)
        copy.write_bytes(before)
    return missed


def test_shared_view_compares_every_file_the_view_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """_same_inputs lists by hand what view_of reads. A read added to view_of or contract_rules without a matching compare
    would share a stale merge-base view and hide a loosened rule, so each file read here must also stop the sharing."""
    root = current().project_root
    reads = {table: _reads(root, table, monkeypatch) for table in ratchet.in_scope_tables(root)}

    assert {*source_registry.part_rels(), "docs/contracts/source-lineage.yaml"} < set().union(*reads.values())
    assert {table: missed for table in reads if (missed := _uncompared(root, tmp_path, table, reads[table]))} == {}


@pytest.mark.parametrize("extra", ["pyproject.toml", "docs/contracts/absent.yaml"])
def test_a_new_read_of_the_view_is_seen_as_uncompared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: str) -> None:
    """The guard above can fail: a file view_of starts to read or probe, present or absent, is reported."""
    root = current().project_root
    real = ratchet.view_of
    monkeypatch.setattr(ratchet, "view_of", lambda root, table: ((root / extra).is_file(), real(root, table))[1])

    assert _uncompared(root, tmp_path, "ops_decisions", _reads(root, "ops_decisions", monkeypatch)) == {extra}
