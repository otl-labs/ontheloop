"""Mirror tests for scripts/checks/contracts/_structural_assumptions.py (docs/contracts/structural-assumptions.yaml)."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from scripts.checks.contracts._structural_assumptions import (
    MOVED_CEILINGS,
    MOVED_IDS,
    ROW_MAX_BYTES,
    check_structural_assumptions,
    load_structural_assumptions,
    row_bytes,
)

_REPO = Path(__file__).resolve().parents[3]
_SIBLING = "docs/contracts/structural-assumptions.yaml"
_CAP = 49152
_MOVED = 17


def _sibling_data() -> dict[str, Any]:
    return yaml.safe_load((_REPO / _SIBLING).read_text(encoding="utf-8"))


def _padded_row(number: int, size: int = ROW_MAX_BYTES) -> dict[str, str]:
    row = {
        "id": f"SA-{number:02d}",
        "assumption": "",
        "location": "AGENTS.md",
        "status": "open",
        "owning_item": "T4.24:c9",
    }
    row["assumption"] = "x" * (size - row_bytes(row))
    assert row_bytes(row) == size
    return row


def _next_free_number() -> int:
    return max(int(r["id"][3:]) for r in load_structural_assumptions()) + 1


def _write(root: Path, data: dict[str, Any]) -> Path:
    path = root / _SIBLING
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, width=10**6), encoding="utf-8")
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copy(_REPO / "AGENTS.md", tmp_path / "AGENTS.md")
    _write(tmp_path, _sibling_data())
    for row in load_structural_assumptions(tmp_path):
        if not row["location"].startswith("dec-"):
            target = tmp_path / row["location"]
            if row["location"].endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
    return tmp_path


def _findings(root: Path, resolves: Callable[[str], bool] = lambda ref: True) -> list[str]:
    return check_structural_assumptions(root, resolves)


def _mutated(root: Path, fn: Callable[[dict[str, Any]], None]) -> list[str]:
    data = _sibling_data()
    fn(data)
    _write(root, data)
    return _findings(root)


def test_new_rows_grow_only_the_sibling(root: Path) -> None:
    ports_path = _REPO / "docs/contracts/ports.yaml"
    assert "structural_assumptions" not in yaml.safe_load(ports_path.read_text(encoding="utf-8"))
    assert ports_path.stat().st_size < _CAP
    budgets = yaml.safe_load((_REPO / "ontheloop/checks/structural_size_budgets.yaml").read_text(encoding="utf-8"))
    assert "ports.yaml" not in budgets["byte_budgets"]
    data = _sibling_data()
    data["structural_assumptions"] = data["structural_assumptions"][:_MOVED] + [
        _padded_row(n) for n in range(_MOVED + 1, _MOVED + 35)
    ]
    path = _write(root, data)
    assert _findings(root) == []
    assert path.stat().st_size < _CAP


def test_row_over_limit_fails(root: Path) -> None:
    n = _next_free_number()
    findings = _mutated(root, lambda d: d["structural_assumptions"].append(_padded_row(n, ROW_MAX_BYTES + 1)))
    assert len(findings) == 1 and f"SA-{n:02d}" in findings[0] and "801" in findings[0] and "800" in findings[0]


def test_moved_row_held_to_its_ceiling(root: Path) -> None:
    ceiling = MOVED_CEILINGS["SA-02"]
    assert ceiling == 3523 and MOVED_IDS == {f"SA-{n:02d}" for n in range(1, _MOVED + 1)}

    def grow(extra: int) -> Callable[[dict[str, Any]], None]:
        def fn(d: dict[str, Any]) -> None:
            row = next(r for r in d["structural_assumptions"] if r["id"] == "SA-02")
            row["assumption"] += "y" * extra

        return fn

    assert _mutated(root, grow(0)) == []
    findings = _mutated(root, grow(1))
    assert len(findings) == 1 and "SA-02" in findings[0]


def test_loader_returns_sa_rows() -> None:
    ids = [r["id"] for r in load_structural_assumptions()[:_MOVED]]
    assert ids == [f"SA-{n:02d}" for n in range(1, _MOVED + 1)]


def test_real_sibling_has_no_findings() -> None:
    assert check_structural_assumptions(_REPO, lambda ref: True) == []


def test_number_clash_between_widths_fails(root: Path) -> None:
    findings = _mutated(root, lambda d: d["structural_assumptions"].append(_padded_row(1) | {"id": "SA-001"}))
    assert any("share a number" in f for f in findings)


def test_non_moved_id_below_the_moved_range_is_limited(root: Path) -> None:
    findings = _mutated(root, lambda d: d["structural_assumptions"].append(_padded_row(0, ROW_MAX_BYTES + 1)))
    assert any("SA-00" in f and "801" in f for f in findings)


def test_max_bytes_above_the_pin_fails(root: Path) -> None:
    findings = _mutated(root, lambda d: d.update(row_limit={"max_bytes": 900}))
    assert any("above the pinned ceiling" in f for f in findings)


def test_max_bytes_above_the_pin_does_not_loosen_rows(root: Path) -> None:
    n = _next_free_number()

    def fn(d: dict[str, Any]) -> None:
        d["row_limit"] = {"max_bytes": 900}
        d["structural_assumptions"].append(_padded_row(n, 850))

    assert any(f"SA-{n:02d}" in f and "850" in f for f in _mutated(root, fn))


def test_row_limit_missing_fails(root: Path) -> None:
    assert any("max_bytes" in f for f in _mutated(root, lambda d: d.pop("row_limit")))


@pytest.mark.parametrize("bad", [0, -5, "800", True, None])
def test_bad_max_bytes_fails(root: Path, bad: Any) -> None:
    assert any("not positive" in f for f in _mutated(root, lambda d: d.update(row_limit={"max_bytes": bad})))


def test_duplicate_id_fails(root: Path) -> None:
    findings = _mutated(root, lambda d: d["structural_assumptions"].append(copy.deepcopy(d["structural_assumptions"][0])))
    assert any("duplicate structural assumption ids" in f for f in findings)


def test_extra_body_key_fails(root: Path) -> None:
    data = _sibling_data()
    data["surprise"] = 1
    _write(root, data)
    with pytest.raises(ValueError, match="surprise"):
        _findings(root)


def test_unresolved_owning_item_fails(root: Path) -> None:
    findings = check_structural_assumptions(root, lambda ref: ref != "T4.24:c9")
    assert any("owning_item 'T4.24:c9' does not resolve" in f for f in findings)


def test_bad_location_fails(root: Path) -> None:
    findings = _mutated(root, lambda d: d["structural_assumptions"][0].update(location="nowhere/at/all.py"))
    assert any("SA-01" in f and "neither an existing path" in f for f in findings)


def test_an_otl_id_is_a_location(root: Path) -> None:
    def at(loc: str) -> list[str]:
        return _mutated(root, lambda d: d["structural_assumptions"][0].update(location=loc))

    assert at("otl-205") == []
    assert any("neither an existing path" in f for f in at("otl-205#c1"))


def test_unknown_semantics_key_fails(root: Path) -> None:
    findings = _mutated(root, lambda d: d["semantics"].update(local_oracle="x"))
    assert any("'local_oracle' names no field" in f for f in findings)


def test_ambient_trigger_must_name_the_file(root: Path) -> None:
    agents = root / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8").replace("structural-assumptions.yaml", "gone.yaml"), encoding="utf-8")
    assert any("no longer names" in f for f in _findings(root))


def test_moved_rows_sit_at_or_below_their_ceilings() -> None:
    sizes = {r["id"]: row_bytes(r) for r in load_structural_assumptions()[:_MOVED]}
    assert all(size <= MOVED_CEILINGS[rid] for rid, size in sizes.items())
    assert sizes["SA-02"] == MOVED_CEILINGS["SA-02"]


def test_bad_id_and_blank_assumption_are_schema_errors(root: Path) -> None:
    n = _next_free_number()
    bad_id = _padded_row(n) | {"id": "bad"}
    with pytest.raises(ValueError, match="must match SA-NN"):
        _mutated(root, lambda d: d["structural_assumptions"].append(bad_id))
    with pytest.raises(ValueError, match="blank assumption"):
        _mutated(root, lambda d: d["structural_assumptions"].append(_padded_row(n) | {"assumption": " "}))


def test_unreadable_file_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        _findings(tmp_path)


def _with_paths(paths: Any) -> Callable[[dict[str, Any]], None]:
    return lambda d: d["structural_assumptions"][0].update(paths=paths)


def test_row_paths_accepted(root: Path) -> None:
    assert not any("paths" in f for f in _mutated(root, _with_paths(["AGENTS.md", ".claude/"])))


@pytest.mark.parametrize(
    "paths",
    [["/abs"], ["a/../b"], ["has space"], ["a/*.py"], ["a\\b"], [""], ["AGENTS.md", "AGENTS.md"]],
)
def test_row_paths_refused(root: Path, paths: list[str]) -> None:
    with pytest.raises(ValueError, match="SA-01"):
        _mutated(root, _with_paths(paths))


def test_live_semantics_cover_paths() -> None:
    assert "paths" in _sibling_data()["semantics"]
