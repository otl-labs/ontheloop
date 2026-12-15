"""Give a tmp repository the pytest test roots this repository declares (rec-6025)."""

from __future__ import annotations

from pathlib import Path


def declare_testpaths(root: Path, *roots: str) -> None:
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        raise FileExistsError(f"{pyproject} already exists; declare_testpaths never overwrites it")
    entries = ", ".join(f'"{r}"' for r in roots)
    pyproject.write_text(f"[tool.pytest.ini_options]\ntestpaths = [{entries}]\n", encoding="utf-8")
    for r in roots:
        (root / r).mkdir(parents=True, exist_ok=True)
