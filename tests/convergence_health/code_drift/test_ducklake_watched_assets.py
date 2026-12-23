"""The DuckLake deploy watcher derives its config entries from path roles and covers every Lambda config asset (rec-6216).

Separate module because test_ducklake.py is a graduated shard's file. Module-level imports are names that exist on the
merge base, so the red-before run fails by assertion, never by collection error.
"""

from __future__ import annotations

import importlib.util
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from unittest import mock

import pytest
import yaml

from scripts.convergence_health.code_drift import DUCKLAKE_SOURCE_PATHSPECS
from scripts.paths import role_rel

_ROOT = Path(__file__).resolve().parents[3]
_REAL_ROLE_REL = role_rel
_SCHEMA_ROLES = {
    "field_semantics": "config/ops_verbs/field_semantics.yaml",
    "field_semantics_static": "config/ops_verbs/field_semantics.static.yaml",
}


def _watched(path: str, specs: object) -> bool:
    for spec in specs:  # type: ignore[attr-defined]
        if any(ch in spec for ch in "*?["):
            if fnmatchcase(path, spec):
                return True
        elif path == spec or path.startswith(spec + "/"):
            return True
    return False


def _config_assets() -> list[str]:
    assets: list[str] = []
    for manifest in sorted((_ROOT / "src" / "lambdas").glob("ducklake_*/manifest.yaml")):
        doc = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        assets.extend(a for a in doc.get("assets") or [] if a.startswith("config/"))
    return assets


def test_every_ducklake_asset_is_watched() -> None:
    assets = _config_assets()
    assert assets, "the DuckLake manifests declare config assets"
    for asset in [*assets, role_rel("field_semantics_static")]:
        assert _watched(asset, DUCKLAKE_SOURCE_PATHSPECS), asset
    for entry in DUCKLAKE_SOURCE_PATHSPECS:
        assert entry not in ("", "."), "a top-level role row would watch the whole repository"
    assert DUCKLAKE_SOURCE_PATHSPECS[-1] == list(DUCKLAKE_SOURCE_PATHSPECS)[-1]
    assert list(DUCKLAKE_SOURCE_PATHSPECS[1:3]) == list(DUCKLAKE_SOURCE_PATHSPECS)[1:3]
    assert len(DUCKLAKE_SOURCE_PATHSPECS) == len(list(DUCKLAKE_SOURCE_PATHSPECS))


def test_watcher_follows_the_roles() -> None:
    def fake(name: str, paths: object = None) -> str:
        return _SCHEMA_ROLES.get(name) or _REAL_ROLE_REL(name)

    with mock.patch("scripts.paths.role_rel", side_effect=fake):
        specs = list(DUCKLAKE_SOURCE_PATHSPECS)
    assert specs.count("config/ops_verbs") == 1
    assert specs.count("config/lambda/ducklake") == 1


def test_directory_role_is_its_own_folder() -> None:
    with mock.patch("scripts.paths.role_rel", side_effect=lambda name, paths=None: "config/ops_verbs/"):
        specs = list(DUCKLAKE_SOURCE_PATHSPECS)
    assert specs.count("config/ops_verbs") == 1
    assert "config" not in specs


def test_matcher_is_git_faithful() -> None:
    assert _watched("config/ops_verbs/a.yaml", ["config/ops_verbs"])
    assert not _watched("config/ops_verbs_x/a.yaml", ["config/ops_verbs"])


def test_pathspecs_resolve_lazily() -> None:
    path = _ROOT / "scripts" / "convergence_health" / "code_drift.py"
    spec = importlib.util.spec_from_file_location("code_drift_lazy_probe", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    with mock.patch("scripts.paths.role_rel", side_effect=ValueError("no role")):
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        with pytest.raises(ValueError, match="no role"):
            list(mod.DUCKLAKE_SOURCE_PATHSPECS)
        assert "field_semantics" in repr(mod.DUCKLAKE_SOURCE_PATHSPECS)


def _strays(tracked: list[str], allowed: list[str]) -> list[str]:
    def admitted(path: str) -> bool:
        return any(path == a or (a.endswith("/") and path.startswith(a)) for a in allowed)

    return [path for path in tracked if not admitted(path)]


def _role_paths() -> list[str]:
    from scripts.paths import role_rel, role_table

    return [role_rel(name) for name, row in role_table().items() if row.root == "project"]


def test_stray_file_is_reported() -> None:
    allowed = ["config/ops_verbs/field_semantics.yaml", "config/lambda/ducklake/"]
    tracked = ["config/ops_verbs/field_semantics.yaml", "config/lambda/ducklake/version.yaml", "config/ops_verbs/stray.yaml"]
    assert _strays(tracked, allowed) == ["config/ops_verbs/stray.yaml"]


def test_watched_config_folders_hold_only_role_files_or_assets() -> None:
    folders = [spec for spec in DUCKLAKE_SOURCE_PATHSPECS if spec.startswith("config/")]
    assert folders
    tracked = subprocess.run(
        ["git", "ls-files", "--", *folders], cwd=_ROOT, capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout.split()
    assert tracked
    assert _strays(tracked, [*_role_paths(), *_config_assets()]) == []


def test_bundled_detector_package_is_watched() -> None:
    bundled: list[str] = []
    for manifest in sorted((_ROOT / "src" / "lambdas").glob("ducklake_*/manifest.yaml")):
        doc = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        for pattern in doc.get("includes") or []:
            if pattern.startswith("src/sensitive_values"):
                bundled.extend(p.relative_to(_ROOT).as_posix() for p in _ROOT.glob(pattern) if p.is_file())
    assert bundled, "a DuckLake manifest includes the detector package"
    for path in bundled:
        assert _watched(path, DUCKLAKE_SOURCE_PATHSPECS), path
