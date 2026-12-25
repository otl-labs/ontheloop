"""Give a tmp repository the pytest test roots and the source roots this repository declares (rec-6025, rec-6814)."""

from __future__ import annotations

from pathlib import Path


def _declare(root: Path, table: str, key: str, entries: tuple[str, ...]) -> None:
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8") if pyproject.exists() else ""
    if f"[{table}]" in text:
        raise FileExistsError(f"{pyproject} already declares [{table}]; a fixture never overwrites it")
    listed = ", ".join(f'"{e}"' for e in entries)
    root.mkdir(parents=True, exist_ok=True)
    pyproject.write_text(f"{text}[{table}]\n{key} = [{listed}]\n", encoding="utf-8")


def declare_testpaths(root: Path, *roots: str) -> None:
    _declare(root, "tool.pytest.ini_options", "testpaths", roots)
    for r in roots:
        (root / r).mkdir(parents=True, exist_ok=True)


def declare_source_roots(root: Path, *roots: str) -> None:
    _declare(root, "tool.mypy", "files", roots or ("scripts", "src"))
