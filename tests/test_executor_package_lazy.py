"""The retired executor package imports nothing eagerly (rec-5866); rec-5868 deletes it with this file."""

from __future__ import annotations

import subprocess
import sys

import pytest


def test_submodule_import_does_not_load_siblings() -> None:
    probe = (
        "import sys, scripts.executor.jsonl_store; "
        "loaded = sorted(m for m in sys.modules if m.startswith('scripts.executor.')); print(','.join(loaded))"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, encoding="utf-8", check=True)
    assert out.stdout.strip() == "scripts.executor.jsonl_store"


def test_package_names_resolve_lazily() -> None:
    import scripts.executor as pkg
    from scripts.executor.postflight import finalize

    assert pkg.finalize is finalize
    assert sorted(pkg.__all__) == pkg.__all__
    with pytest.raises(AttributeError):
        _ = pkg.not_a_name
