"""The reconcile-pending gate reads a $ref field's derivation from its target, each side against its own copy (rec-6454).

Real tmp_path git repositories only; the live repository is never touched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.checks.ops_governance import validate_reconcile_pending_gate as gate

_REF = "fields:\n  cost_usd: {$ref: 'usage.yaml#/contract/fields/cost_usd'}\n"
_READ = "fields:\n  cost_usd: {derivation: {timing: read}}\n"
_STORED = "fields:\n  cost_usd: {}\n"


def _repo(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    contracts = repo / "docs" / "contracts"
    contracts.mkdir(parents=True)
    (repo / gate.role_rel("field_semantics_static")).parent.mkdir(parents=True, exist_ok=True)
    (repo / gate.role_rel("field_semantics_static")).write_text("dormant_ops_tables: {}\nsmoke_ops_tables: {}\n")
    for name, text in base.items():
        (contracts / name).write_text(text)
    for cmd in (
        ["init", "-q"],
        ["config", "user.email", "t@t.com"],
        ["config", "user.name", "t"],
        ["add", "-A"],
        ["commit", "-q", "-m", "base"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        subprocess.run(["git", *cmd], cwd=repo, check=True)
    for name, text in head.items():
        (contracts / name).write_text(text)
    return repo


def test_moving_a_read_derived_field_behind_a_ref_adds_no_column(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"telemetry_x.yaml": _READ}, {"telemetry_x.yaml": _REF, "usage.yaml": _READ})
    assert gate._diff_added_columns(repo) == {}


def test_base_side_ref_resolves_against_the_base_target(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"telemetry_x.yaml": _REF, "usage.yaml": _READ}, {"usage.yaml": _STORED})
    assert gate._diff_added_columns(repo) == {"telemetry_x": {"cost_usd"}}


def test_an_unreadable_target_or_malformed_pointer_counts_as_stored(tmp_path: Path) -> None:
    head = {"telemetry_x.yaml": _REF + "  b: {$ref: no-fragment}\n"}
    repo = _repo(tmp_path, {"telemetry_x.yaml": "fields: {}\n"}, head)
    assert gate._diff_added_columns(repo) == {"telemetry_x": {"b", "cost_usd"}}


def test_a_non_string_ref_counts_as_stored(tmp_path: Path) -> None:
    head = {"telemetry_x.yaml": "fields:\n  b: {$ref: 7}\n"}
    repo = _repo(tmp_path, {"telemetry_x.yaml": "fields: {}\n"}, head)

    assert gate._diff_added_columns(repo) == {"telemetry_x": {"b"}}
