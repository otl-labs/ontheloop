"""Splat-reading nodes for scripts/checks/verification/validate_tier_demotion_markers.py (Decision 187).

Concern-split from test_validate_tier_demotion_markers.py (near its SLOC cap); builds its own git-repo fixtures.
A manifest's `pre_globs` may splat single-binding all-string tuples of scripts/checks/_schema.py; the gate
resolves each side against that side's own _schema blob.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

from scripts.checks import _common
from scripts.checks.verification import validate_tier_demotion_markers as gate

_MANIFEST = "scripts/checks/fake/_manifest.py"
_SCHEMA = "scripts/checks/_schema.py"
_DECISIONS = (
    "## Decision 501: Authorizes synthetic_check_a's tier demotion for testing (Decided)\n\n"
    "**Status:** Decided\n**Date:** 2026-01-01\n**Decision:** Authorizes synthetic_check_a's tier demotion.\n\n---\n"
)
_IMPORT = "from scripts.checks._schema import Entry, CORE\n"
_FILES = {"src/a/x.py": "", "src/b/y.py": "", "src/c/z.py": ""}


def _schema(*globs: str) -> str:
    return "CORE = (" + "".join(f'"{g}", ' for g in globs) + ")\n"


def _manifest(pre_globs: str, *, imports: str = _IMPORT, trailer: str = "") -> str:
    return (
        f'{imports}\nENTRIES = (\n    Entry(\n        name="synthetic_check_a",\n'
        f'        module="scripts.checks.fake.a",\n        attr="a",\n        pre=True,\n'
        f"        pre_globs={pre_globs},\n    ),{trailer}\n)\n"
    )


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _repo(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    for stage, files in (("base", base), ("head", head)):
        for rel, content in {**_FILES, "docs/DECISIONS.md": _DECISIONS, **files}.items():
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", stage)
        if stage == "base":
            _git(repo, "update-ref", "refs/remotes/origin/main", _git(repo, "rev-parse", "HEAD"))
    return repo


def _sub(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir()
    return path


def _run(repo: Path) -> list[str]:
    failed: list[str] = []
    with patch.object(_common, "ROOT", repo):
        gate.validate_tier_demotion_markers(failed, root=repo)
    return failed


def test_splat_of_equal_tuple_is_clean(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest('("src/a/**", "src/b/**")'), _SCHEMA: _schema("src/a/**", "src/b/**")}
    head = {_MANIFEST: _manifest("(*CORE,)"), _SCHEMA: _schema("src/a/**", "src/b/**")}
    assert _run(_repo(tmp_path, base, head)) == []


def test_narrowed_schema_tuple_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest("(*CORE,)"), _SCHEMA: _schema("src/a/**", "src/b/**")}
    head = {_MANIFEST: _manifest("(*CORE,)"), _SCHEMA: _schema("src/a/**")}
    assert _run(_repo(tmp_path, base, head)) != []


def test_unresolved_splat_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest('("src/a/**",)')}
    head_missing = {_MANIFEST: _manifest("(*CORE,)")}
    assert _run(_repo(tmp_path, base, head_missing)) != []


def test_unresolved_base_splat_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest("(*CORE,)")}
    head = {_MANIFEST: _manifest('("src/a/**",)'), _SCHEMA: _schema("src/a/**")}
    assert _run(_repo(tmp_path, base, head)) != []


def test_non_literal_element_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest('("src/a/**", "src/b/**")')}
    head = {_MANIFEST: _manifest('("src/a/**", "src/b/**", GLOB)', imports=_IMPORT + 'GLOB = "x"\n')}
    assert _run(_repo(tmp_path, base, head)) != []


def test_whole_value_name_replacing_literal_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest('("src/a/**",)')}
    head = {_MANIFEST: _manifest("WHOLE", imports=_IMPORT + 'WHOLE = ("src/a/**",)\n')}
    assert _run(_repo(tmp_path, base, head)) != []


def test_splat_plus_dropped_literal_still_fails(tmp_path: Path) -> None:
    base = {_MANIFEST: _manifest('("src/a/**", "src/c/**")'), _SCHEMA: _schema("src/a/**")}
    head = {_MANIFEST: _manifest("(*CORE,)"), _SCHEMA: _schema("src/a/**")}
    assert _run(_repo(tmp_path, base, head)) != []


def test_unresolvable_head_fails_without_marker_escape(tmp_path: Path) -> None:
    marker = "  # tier-demotion-approved: dec-501 synthetic_check_a narrowed on purpose"
    brand_new = {_MANIFEST: _manifest("(*MISSING,)", trailer=marker)}
    assert _run(_repo(_sub(tmp_path, "new"), {}, brand_new)) != []
    base = {_MANIFEST: _manifest('("src/a/**",)')}
    assert _run(_repo(_sub(tmp_path, "marked"), base, brand_new)) != []


def test_unresolvable_head_message_names_the_entry(tmp_path: Path, capsys) -> None:
    head = {_MANIFEST: _manifest("(*MISSING,)")}
    assert _run(_repo(tmp_path, {}, head)) != []
    assert "synthetic_check_a" in capsys.readouterr().out


def test_manifest_that_runs_code_fails(tmp_path: Path, capsys) -> None:
    """The manifest that rewrites the shared tuple splats nothing itself, so only its own shape can show it."""
    schema = {_SCHEMA: _schema("src/a/**")}
    base = {_MANIFEST: _manifest('("src/a/**",)'), **schema}
    write = 'from scripts.checks import _schema\nsetattr(_schema, "CORE", ())\n'
    head = {_MANIFEST: _manifest('("src/a/**",)', imports=write + _IMPORT), **schema}
    assert _run(_repo(tmp_path, base, head)) != []
    assert f"{_MANIFEST}: line 2: code beyond" in capsys.readouterr().out


def test_code_inside_an_entry_fails(tmp_path: Path, capsys) -> None:
    """`owner` decides no tier, so no field rule reads it; the shape rule does."""
    schema = {_SCHEMA: _schema("src/a/**")}
    imports = "from scripts.checks import _schema\n" + _IMPORT
    clean = _manifest('("src/a/**",)', imports=imports, trailer=' Entry(name="b", module="m", attr="b", owner="x"),')
    head = {_MANIFEST: clean.replace('owner="x"', 'owner=setattr(_schema, "CORE", ())'), **schema}
    assert _run(_repo(tmp_path, {_MANIFEST: clean, **schema}, head)) != []
    assert "code beyond the _schema imports" in capsys.readouterr().out


def test_deleted_manifest_is_not_judged_for_its_shape(tmp_path: Path) -> None:
    unsequenced = _manifest("None").replace("        pre=True,\n", "")
    repo = _repo(tmp_path, {_MANIFEST: unsequenced}, {"src/d/w.py": ""})
    (repo / _MANIFEST).unlink()
    assert _run(repo) == []
