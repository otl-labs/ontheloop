"""The tier resolver, the persona host adapter and the image pin find their files through the path resolver (rec-5961)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ontheloop.paths import contract_rel, role_rel, use_project
from ontheloop.paths import roots as resolver
from scripts.checks.hygiene._repo_paths import _counted, _load, path_sites
from scripts.checks.hygiene.validate_file_location_roots import root_sites
from scripts.llm import tier_selection
from src.persona_hosts import image_pin
from src.persona_hosts.local_container import adapter
from tests.fixtures import litellm_capture as cap
from tests.fixtures.project_root import make_fixture_project

MODULES = ("scripts/llm/tier_selection.py", "src/persona_hosts/image_pin.py", "src/persona_hosts/local_container/adapter.py")


def _registry(root: Path, variable: str) -> None:
    target = root / contract_rel("project-configuration.yaml")
    target.parent.mkdir(parents=True, exist_ok=True)
    row = {"id": "ports.run_persona.litellm.api_key.primary", "variable": variable}
    target.write_text(yaml.safe_dump({"settings": [row]}), encoding="utf-8")


def test_settings_registry_read_from_release_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    release, project = tmp_path / "release", make_fixture_project(tmp_path)
    _registry(release, "SHIPPED_KEY")
    _registry(project, "PROJECT_KEY")
    monkeypatch.setattr(resolver, "_CHECKOUT", release)
    with use_project(project):
        assert adapter._key_variables() == {"SHIPPED_KEY"}


def test_the_models_come_from_the_shipped_checkout_and_never_from_the_active_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release, project = cap.contracts_copy(tmp_path / "release"), make_fixture_project(tmp_path)
    registry = release / contract_rel("inference-provider.yaml")
    registry.write_text(registry.read_text(encoding="utf-8") + "\nplanted: shipped\n", encoding="utf-8")
    expected = tier_selection.load(release), tier_selection.load_capability(release)
    monkeypatch.setattr(resolver, "_CHECKOUT", release)
    with use_project(project):
        assert tier_selection.load() == expected[0]
        assert tier_selection.load_capability() == expected[1]
    assert expected[0][0]["planted"] == "shipped"


def test_the_pin_path_is_the_shipped_persona_image_role() -> None:
    assert image_pin.PIN_PATH == role_rel("persona_image") == "config/persona_image.yaml"


def test_the_three_modules_hold_no_root_and_no_path_of_their_own() -> None:
    root = resolver.release_root()
    table, rows, index = _load(root)
    for rel in MODULES:
        text = (root / rel).read_text(encoding="utf-8")
        assert root_sites(text)[0] == [], rel
        assert _counted(rel, path_sites(text, index, table) or [], rows) == [], rel
