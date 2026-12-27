"""validate_vendor_sdk_boundary and the vendor-sdk-freeze import-linter contracts (Decision 293, rec-5571)."""

from __future__ import annotations

import configparser
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks import _common, registry
from scripts.checks.deps import validate_vendor_sdk_boundary as vsb

REPO = Path(__file__).resolve().parents[3]
LINT = Path(sys.executable).parent / "lint-imports"
_BODY = "\n".join(f"x{i} = {i}" for i in range(25))

_PORTS = {
    "ports": [
        {"id": "store", "adapters": [{"id": "s3", "status": "implemented", "location": "src/store/adapter.py"}]},
        {"id": "model", "adapters": [{"id": "litellm", "status": "implemented", "location": "src/llm/"}]},
    ]
}
_BOUNDARY: dict[str, Any] = {
    "vendor_families": {"aws": ["boto3", "botocore"], "llm": ["litellm"]},
    "family_adapters": {"aws": ["store.s3"], "llm": ["model.litellm"]},
    "neutral_imports": {"yaml": "parsing"},
}
_EDGES = {
    "aws": ["src.store.adapter -> botocore", "scripts.legacy -> boto3"],
    "llm": ["src.llm.backend -> litellm"],
}
_FILES = {
    "src/__init__.py": "",
    "src/core.py": "import yaml\n",
    "src/store/__init__.py": "",
    "src/store/adapter.py": "import botocore\n",
    "src/llm/__init__.py": "",
    "src/llm/backend.py": "import litellm\n",
    "scripts/__init__.py": "",
    "scripts/legacy.py": f"import boto3\n{_BODY}\n",
}


def _linter(
    edges: dict[str, list[str]],
    *,
    roots: str = "src scripts",
    fams: dict | None = None,
    extra: dict | None = None,
    top: str = "",
) -> str:
    out = ["[importlinter]"]
    if roots:
        out.append("root_packages =\n" + "".join(f"    {r}\n" for r in roots.split()).rstrip("\n"))
    out.append("include_external_packages = True" + (f"\n{top}" if top else ""))
    for fam, names in (fams or _BOUNDARY["vendor_families"]).items():
        sec = {
            "name": f"vendor-sdk-freeze-{fam}",
            "type": "forbidden",
            "source_modules": "\n" + "".join(f"    {r}\n" for r in roots.split()).rstrip("\n"),
            "forbidden_modules": "\n" + "".join(f"    {n}\n" for n in names).rstrip("\n"),
            "allow_indirect_imports": "True",
            "ignore_imports": "\n    # block\n" + "".join(f"    {e}\n" for e in edges.get(fam, [])).rstrip("\n"),
            **(extra or {}).get(fam, {}),
        }
        out.append(f"\n[importlinter:contract:vendor-sdk-freeze-{fam}]\n" + "\n".join(f"{k} = {v}" for k, v in sec.items()))
    return "\n".join(out) + "\n"


class Repo:
    def __init__(self, path: Path, *, boundary: bool = True) -> None:
        self.path = path
        self.git("init", "-q")
        for rel, text in _FILES.items():
            self.write(rel, text)
        self.write(".importlinter", _linter(_EDGES))
        self.write("docs/contracts/ports.yaml", yaml.safe_dump(_PORTS))
        if boundary:
            self.write("docs/contracts/import-boundary.yaml", yaml.safe_dump(_BOUNDARY))
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True, check=True)

    def write(self, rel: str, text: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "next")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def linter(self, edges: dict[str, list[str]], **kw: object) -> None:
        self.write(".importlinter", _linter(edges, **kw))  # type: ignore[arg-type]

    def boundary(self, **over: object) -> None:
        self.write("docs/contracts/import-boundary.yaml", yaml.safe_dump({**_BOUNDARY, **over}))

    def ports(self, doc: dict) -> None:
        self.write("docs/contracts/ports.yaml", yaml.safe_dump(doc))


def _check(repo: Repo, monkeypatch: pytest.MonkeyPatch, base: str | None = "base") -> list[str]:
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: repo.base if base == "base" else base)
    failed: list[str] = []
    vsb.validate_vendor_sdk_boundary(failed, root=repo.path)
    return failed


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    return Repo(tmp_path)


def _real_contract(tmp_path: Path, edges: list[str]) -> Path:
    cfg = configparser.ConfigParser()
    cfg.read_string((REPO / ".importlinter").read_text(encoding="utf-8"))
    top = dict(cfg["importlinter"])
    sec = dict(cfg["importlinter:contract:vendor-sdk-freeze-aws"])
    sec["source_modules"] = "\n    src"
    sec["ignore_imports"] = "\n" + "".join(f"    {e}\n" for e in edges).rstrip("\n")
    top["root_packages"] = "\n    src"

    def render(options: dict[str, str]) -> str:
        return "\n".join(f"{k} = {v.replace(chr(10), chr(10) + '    ')}" for k, v in options.items())

    text = "[importlinter]\n" + render(top)
    text += "\n\n[importlinter:contract:vendor-sdk-freeze-aws]\n" + render(sec) + "\n"
    (tmp_path / ".importlinter").write_text(text, encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def _lint(path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(LINT), ".importlinter"], cwd=path, capture_output=True, text=True, check=False)


def test_new_boto3_import_outside_adapter_fails(tmp_path: Path) -> None:
    root = _real_contract(tmp_path, [])
    (root / "src" / "core.py").write_text("def f():\n    import boto3\n    return boto3\n", encoding="utf-8")
    result = _lint(root)
    assert result.returncode != 0
    assert "vendor-sdk-freeze-aws" in result.stdout
    assert "src.core -> boto3" in result.stdout


def test_import_through_an_adapter_is_allowed(tmp_path: Path) -> None:
    root = _real_contract(tmp_path, ["src.adapter -> botocore"])
    (root / "src" / "core.py").write_text("import src.adapter\n", encoding="utf-8")
    (root / "src" / "adapter.py").write_text("import botocore\n", encoding="utf-8")
    assert _lint(root).returncode == 0


def test_dead_exception_fails(tmp_path: Path) -> None:
    root = _real_contract(tmp_path, ["src.core -> boto3"])
    (root / "src" / "core.py").write_text("x = 1\n", encoding="utf-8")
    assert _lint(root).returncode != 0


def test_baseline_repo_is_clean(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _check(repo, monkeypatch) == []


def test_package_less_directory_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/pkg/mod.py", "x = 1\n")
    failed = _check(repo, monkeypatch)
    assert any("scripts/pkg" in f and "__init__.py" in f for f in failed)


def test_family_contract_mismatch_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter(_EDGES, fams={"aws": ["boto3"], "llm": ["litellm"]})
    assert any("forbidden_modules" in f for f in _check(repo, monkeypatch))


def test_unclassified_import_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/core.py", "import requests\n")
    failed = _check(repo, monkeypatch)
    assert any("requests" in f and "unclassified" in f and "src.core" in f for f in failed)


def test_new_legacy_edge_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/other.py", "import boto3\n")
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "scripts.other -> boto3"]})
    assert any("exceptions never grow" in f for f in _check(repo, monkeypatch))


def test_removed_edge_passes(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/legacy.py", f"{_BODY}\n")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore"]})
    assert _check(repo, monkeypatch) == []


def test_swap_without_rename_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/legacy.py", f"{_BODY}\n")
    repo.write("scripts/other.py", "import boto3\nimport os\n")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore", "scripts.other -> boto3"]})
    assert any("scripts.other -> boto3" in f for f in _check(repo, monkeypatch))


def test_renamed_importer_passes(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.git("mv", "scripts/legacy.py", "scripts/moved.py")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore", "scripts.moved -> boto3"]})
    assert _check(repo, monkeypatch) == []


def test_moved_importer_with_alias_passes(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/new_home.py", f"import boto3\n{_BODY}\n")
    repo.write("scripts/legacy.py", "from scripts.new_home import *  # noqa: F403\n")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore", "scripts.new_home -> boto3"]})
    assert _check(repo, monkeypatch) == []


def test_copy_fan_out_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("one", "two"):
        repo.write(f"scripts/{name}.py", f"import boto3\n{_BODY}\n")
    repo.write("scripts/legacy.py", "from scripts.one import *  # noqa: F403\n")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore", "scripts.one -> boto3", "scripts.two -> boto3"]})
    failed = _check(repo, monkeypatch)
    assert any("one exception never funds two" in f for f in failed)


def test_edge_at_base_adapter_location_passes(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/store/adapter.py", "import botocore\nimport boto3\n")
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "src.store.adapter -> boto3"]})
    assert _check(repo, monkeypatch) == []


def test_adapter_registered_in_same_change_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/newadapter.py", "import boto3\n")
    adapters = [*_PORTS["ports"][0]["adapters"], {"id": "gcs", "status": "implemented", "location": "src/newadapter.py"}]
    repo.ports({"ports": [{"id": "store", "adapters": adapters}, _PORTS["ports"][1]]})
    repo.boundary(family_adapters={"aws": ["store.s3", "store.gcs"], "llm": ["model.litellm"]})
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "src.newadapter -> boto3"]})
    assert any("src.newadapter -> boto3" in f for f in _check(repo, monkeypatch))


def test_adapter_of_another_family_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/llm/backend.py", "import litellm\nimport boto3\n")
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "src.llm.backend -> boto3"]})
    assert any("src.llm.backend -> boto3" in f for f in _check(repo, monkeypatch))


def test_unknown_family_adapter_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.boundary(family_adapters={"aws": ["store.s3", "store.missing"], "llm": ["model.litellm"]})
    assert any("store.missing" in f for f in _check(repo, monkeypatch))


def test_root_package_removed_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter({"aws": ["src.store.adapter -> botocore"], "llm": _EDGES["llm"]}, roots="src")
    assert any("root package scripts was removed" in f for f in _check(repo, monkeypatch))


def test_adapter_location_widened_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.ports(
        {
            "ports": [
                {"id": "store", "adapters": [{"id": "s3", "status": "implemented", "location": "src/store/"}]},
                _PORTS["ports"][1],
            ]
        }
    )
    assert any("location changed" in f for f in _check(repo, monkeypatch))


def test_file_adapter_turned_package_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.git("mv", "src/store/adapter.py", "src/store/adapter_pkg_init.py")
    repo.git("rm", "-q", "-f", "src/store/adapter_pkg_init.py")
    repo.write("src/store/adapter/__init__.py", "import botocore\n")
    repo.write("src/store/adapter/sub.py", "import boto3\n")
    repo.ports(
        {
            "ports": [
                {
                    "id": "store",
                    "adapters": [{"id": "s3", "status": "implemented", "location": "src/store/adapter/__init__.py"}],
                },
                _PORTS["ports"][1],
            ]
        }
    )
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "src.store.adapter.sub -> boto3"]})
    assert any("location changed" in f for f in _check(repo, monkeypatch))


def test_adapter_prefix_is_segment_bounded(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/llm_x.py", "import litellm\n")
    repo.linter({**_EDGES, "llm": [*_EDGES["llm"], "src.llm_x -> litellm"]})
    assert any("src.llm_x -> litellm" in f for f in _check(repo, monkeypatch))


def test_family_removed_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.git("rm", "-q", "-r", "src/llm")
    repo.boundary(vendor_families={"aws": ["boto3", "botocore"]}, family_adapters={"aws": ["store.s3"]})
    repo.linter({"aws": _EDGES["aws"]}, fams={"aws": ["boto3", "botocore"]})
    assert any("vendor family llm was removed" in f for f in _check(repo, monkeypatch))


def test_new_family_with_exceptions_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/core.py", "import yaml\nimport duckdb\n")
    fams = {**_BOUNDARY["vendor_families"], "duckdb": ["duckdb"]}
    repo.boundary(vendor_families=fams, family_adapters={**_BOUNDARY["family_adapters"], "duckdb": ["store.s3"]})
    repo.linter({**_EDGES, "duckdb": ["src.core -> duckdb"]}, fams=fams)
    assert any("src.core -> duckdb" in f for f in _check(repo, monkeypatch))


def test_no_base_skips(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("scripts/other.py", "import boto3\n")
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "scripts.other -> boto3"]})
    assert _check(repo, monkeypatch, base=None) == []


def test_first_authoring_does_not_ratchet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = Repo(tmp_path, boundary=False)
    repo.boundary()
    assert _check(repo, monkeypatch) == []


@pytest.mark.parametrize(
    "extra",
    [{"type": "layers"}, {"unmatched_ignore_imports_alerting": "none"}, {"as_packages": "False"}],
)
def test_contract_type_or_alerting_changed_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch, extra: dict) -> None:
    repo.linter(_EDGES, extra={"aws": extra})
    failed = _check(repo, monkeypatch)
    assert any("vendor-sdk-freeze-aws" in f for f in failed)


def test_wildcard_exception_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "scripts.* -> boto3"]})
    assert any("wildcard" in f for f in _check(repo, monkeypatch))


def test_contract_option_outside_allowlist_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter(_EDGES, extra={"aws": {"as_packages": "False"}})
    assert any("as_packages" in f for f in _check(repo, monkeypatch))
    for top in ("exclude_type_checking_imports = True", "contract_types =\n    forbidden: x.Y"):
        repo.linter(_EDGES, top=top)
        assert any(top.split()[0] in f for f in _check(repo, monkeypatch))


def test_shadowing_config_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("setup.cfg", "[importlinter]\nroot_packages = src\n")
    assert any("setup.cfg" in f for f in _check(repo, monkeypatch))


def test_malformed_boundary_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.boundary(vendor_families={"aws": "boto3"})
    assert any("vendor_families" in f for f in _check(repo, monkeypatch))
    repo.boundary()
    repo.write(".importlinter", "[importlinter]\ninclude_external_packages = True\n")
    assert any("root_packages" in f for f in _check(repo, monkeypatch))


def test_boundary_contract_is_gated() -> None:
    gated = yaml.safe_load((REPO / "docs/contracts/approval-routing.yaml").read_text(encoding="utf-8"))["gated"]["yaml_keys"]
    assert gated["docs/contracts/import-boundary.yaml"] == ["neutral_imports", "family_adapters"]


def test_repository_is_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "validate_vendor_sdk_boundary" in registry.all_checks()
    monkeypatch.setattr(_common, "status_diff_base", lambda root=None: "HEAD")
    failed: list[str] = []
    vsb.validate_vendor_sdk_boundary(failed, root=REPO)
    assert failed == []


def _fails_with(repo: Repo, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    assert any(text in f for f in _check(repo, monkeypatch))


@pytest.mark.parametrize(
    ("content", "expected"),
    [("a: [", "does not parse"), ("- 1\n", "not a mapping"), ("neutral_imports: {yaml: ''}\n", "vendor_families")],
)
def test_malformed_boundary_shapes_fail(repo: Repo, monkeypatch: pytest.MonkeyPatch, content: str, expected: str) -> None:
    repo.write("docs/contracts/import-boundary.yaml", content)
    _fails_with(repo, monkeypatch, expected)


def test_neutral_imports_shape_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.boundary(neutral_imports={"yaml": ""})
    _fails_with(repo, monkeypatch, "neutral_imports must map")


def test_unparsable_ports_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("docs/contracts/ports.yaml", "a: [")
    _fails_with(repo, monkeypatch, "stale entry")


def test_missing_and_unparsable_linter_fail(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write(".importlinter", "[importlinter\n")
    _fails_with(repo, monkeypatch, "does not parse")
    (repo.path / ".importlinter").unlink()
    _fails_with(repo, monkeypatch, "is absent")


def test_boundary_absent_at_head_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo.path / "docs/contracts/import-boundary.yaml").unlink()
    _fails_with(repo, monkeypatch, "is absent")


def test_unbuildable_graph_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("src/bad.py", "def (:\n")
    _fails_with(repo, monkeypatch, "import graph could not be built")


def test_unlocatable_root_package_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter(_EDGES, roots="src scripts ghost")
    _fails_with(repo, monkeypatch, "ghost cannot be located")


def test_include_external_packages_must_be_true(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write(
        ".importlinter", _linter(_EDGES).replace("include_external_packages = True", "include_external_packages = False")
    )
    _fails_with(repo, monkeypatch, "include_external_packages must be True")


def test_pyproject_shadow_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("pyproject.toml", "[tool.importlinter]\nroot_packages = ['src']\n")
    _fails_with(repo, monkeypatch, "pyproject.toml")


def test_contract_roots_and_indirect_flag_fail(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter(_EDGES, extra={"aws": {"allow_indirect_imports": "False", "source_modules": "\n    src"}})
    failed = _check(repo, monkeypatch)
    assert any("source_modules must equal" in f for f in failed)
    assert any("allow_indirect_imports must be True" in f for f in failed)


def test_adapter_location_of_whole_root_package_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.ports(
        {
            "ports": [
                {"id": "store", "adapters": [{"id": "s3", "status": "implemented", "location": "src/"}]},
                _PORTS["ports"][1],
            ]
        }
    )
    _fails_with(repo, monkeypatch, "whole root package")


def test_contract_and_family_must_pair(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter(_EDGES, fams={"aws": ["boto3", "botocore"], "duckdb": ["duckdb"]})
    failed = _check(repo, monkeypatch)
    assert any("has no family in vendor_families" in f for f in failed)
    assert any("vendor family llm has no" in f for f in failed)


def test_name_in_neutral_and_family_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.boundary(neutral_imports={"yaml": "parsing", "boto3": "wrong"})
    repo.write("src/core.py", "import yaml\nimport boto3\n")
    _fails_with(repo, monkeypatch, "more than one of neutral_imports")


def test_family_dropping_a_name_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.boundary(
        vendor_families={"aws": ["boto3"], "llm": ["litellm"]}, neutral_imports={"yaml": "parsing", "botocore": "moved"}
    )
    repo.linter({"aws": ["scripts.legacy -> boto3"], "llm": _EDGES["llm"]}, fams={"aws": ["boto3"], "llm": ["litellm"]})
    _fails_with(repo, monkeypatch, "dropped names")


def test_unresolvable_base_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(root: object = None) -> str:
        raise RuntimeError("no base")

    monkeypatch.setattr(_common, "status_diff_base", boom)
    failed: list[str] = []
    vsb.validate_vendor_sdk_boundary(failed, root=repo.path)
    assert any("diff base could not be resolved" in f for f in failed)


def test_broken_linter_at_base_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    good = (repo.path / ".importlinter").read_text(encoding="utf-8")
    repo.write(".importlinter", "[importlinter\n")
    repo.commit()
    repo.write(".importlinter", good)
    _fails_with(repo, monkeypatch, "does not parse")


def test_adapter_outside_root_packages_exempts_nothing(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    adapters = [*_PORTS["ports"][0]["adapters"], {"id": "tf", "status": "implemented", "location": "terraform/x.tf"}]
    repo.ports({"ports": [{"id": "store", "adapters": adapters}, _PORTS["ports"][1]]})
    repo.boundary(family_adapters={"aws": ["store.s3", "store.tf"], "llm": ["model.litellm"]})
    repo.commit()
    repo.write("scripts/other.py", "import boto3\n")
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "scripts.other -> boto3"]})
    _fails_with(repo, monkeypatch, "scripts.other -> boto3")


def test_families_leg_needs_a_parsed_config() -> None:
    assert vsb._leg_families(REPO, vsb._Snap()) == []


def _break_load(repo: Repo) -> None:
    repo.write(".importlinter", "not an ini file\n")


def _break_graph(repo: Repo) -> None:
    repo.write("src/core.py", "def (:\n")


def _break_families(repo: Repo) -> None:
    repo.boundary(vendor_families={**_BOUNDARY["vendor_families"], "aws": ["boto3"]})


@pytest.mark.parametrize(
    ("break_it", "reason"),
    [
        (_break_load, "the boundary files did not load"),
        (_break_graph, "the import graph could not be built"),
        (_break_families, "an earlier leg failed"),
    ],
)
def test_ratchet_reported_skipped_when_earlier_leg_fails(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], break_it: Any, reason: str
) -> None:
    break_it(repo)
    registry.pop_declaration()
    assert _check(repo, monkeypatch)
    declared = registry.pop_declaration()
    assert declared is not None and (declared.kind, declared.reason) == ("skipped", f"{reason}; the ratchet leg did not run")
    assert f"  SKIP: {reason}; the ratchet leg did not run (ratchet leg)\n" in capsys.readouterr().out


def _move_an_importer(repo: Repo) -> None:
    (repo.path / "scripts/legacy.py").rename(repo.path / "scripts/moved.py")
    repo.linter({**_EDGES, "aws": ["src.store.adapter -> botocore", "scripts.moved -> boto3"]})


def test_move_detection_failure_is_reported(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    _move_an_importer(repo)
    assert _check(repo, monkeypatch) == []
    repo.git("init", "-q", "nested")
    (error,) = _check(repo, monkeypatch)
    assert "move detection failed: git add exited 128 (" in error and "ratchets were not evaluated" in error


@pytest.mark.parametrize("command", ["rev-parse", "add", "diff"])
def test_every_git_call_of_move_detection_is_checked(repo: Repo, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    _move_an_importer(repo)
    repo.linter(
        {"aws": ["src.store.adapter -> botocore", "scripts.moved -> boto3"], "llm": []}, fams={"aws": ["boto3", "botocore"]}
    )
    real = vsb._run

    def run(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 3, "", "") if args[0] == command else real(root, *args, env=env)

    monkeypatch.setattr(vsb, "_run", run)
    errors = vsb._leg_ratchet(repo.path, repo.base, vsb._load(repo.path, None), vsb._load(repo.path, repo.base), ["."])
    assert any("contract vendor-sdk-freeze-llm was removed" in e for e in errors), "removals need no move detection"
    assert f"move detection failed: git {command} exited 3 (no message); the adapter-location" in errors[-1]
    assert not any("gained exception" in e for e in errors)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("ls-files", "the files cannot be listed: git ls-files exited 3 (no message)"),
        ("ls-tree", "docs/contracts/import-boundary.yaml (BASE) cannot be read: git ls-tree exited 3 (no message)"),
        ("show", "docs/contracts/import-boundary.yaml (BASE) cannot be read: git show exited 3 (no message)"),
    ],
)
def test_unreadable_git_listing_or_base_fails(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, command: str, expected: str
) -> None:
    real = vsb._run

    def run(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 3, "", "") if args[0] == command else real(root, *args, env=env)

    assert _check(repo, monkeypatch) == []
    monkeypatch.setattr(vsb, "_run", run)
    failed = _check(repo, monkeypatch)
    assert failed[0].startswith(f"Vendor SDK boundary: {expected.replace('BASE', repo.base)}")
    assert len(failed) == (1 if command == "ls-files" else 3), "one entry for each file that cannot be read"


def test_a_base_that_git_cannot_find_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.linter({**_EDGES, "aws": [*_EDGES["aws"], "scripts.other -> boto3"]})
    failed = _check(repo, monkeypatch, base="0" * 40)
    assert len(failed) == 3 and all("cannot be read: git ls-tree exited " in f for f in failed)


@pytest.mark.parametrize(
    ("rel", "content", "expected"),
    [
        ("setup.cfg", b"no section\n", "setup.cfg does not parse, so whether it shadows .importlinter is unknown"),
        ("setup.cfg", b"\xff", "setup.cfg (HEAD) cannot be read"),
        ("pyproject.toml", b"a = [", "pyproject.toml does not parse, so whether it shadows .importlinter is unknown"),
        ("docs/contracts/ports.yaml", b"a: [", "docs/contracts/ports.yaml (HEAD) does not parse"),
        ("docs/contracts/ports.yaml", b"- 1\n", "docs/contracts/ports.yaml (HEAD) has no ports list"),
        ("docs/contracts/ports.yaml", b"\xff", "docs/contracts/ports.yaml (HEAD) cannot be read"),
        ("docs/contracts/ports.yaml", None, "docs/contracts/ports.yaml (HEAD) is absent"),
        (".importlinter", b"\xff", ".importlinter (HEAD) cannot be read"),
        ("docs/contracts/import-boundary.yaml", b"\xff", "docs/contracts/import-boundary.yaml (HEAD) cannot be read"),
    ],
)
def test_malformed_inputs_fail_as_entries(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, rel: str, content: bytes | None, expected: str
) -> None:
    if content is None:
        (repo.path / rel).unlink()
    else:
        (repo.path / rel).write_bytes(content)
    (error,) = _check(repo, monkeypatch)
    assert error.startswith(f"Vendor SDK boundary: {expected}")


def test_broken_ports_at_base_fails(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    repo.write("docs/contracts/ports.yaml", "a: [")
    repo.commit()
    repo.ports(_PORTS)
    (error,) = _check(repo, monkeypatch)
    assert error.startswith(f"Vendor SDK boundary: docs/contracts/ports.yaml ({repo.base}) does not parse")
