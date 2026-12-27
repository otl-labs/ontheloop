"""The ontheloop package importable from its source folder, whether or not it is installed.

Without an installed package, `import ontheloop` in a pytest run finds the settings folder of the same name.
A bridge until the package is installed wherever tests run (Decision 292 cl.3).
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from scripts.checks._common import ROOT
from scripts.checks._source_roots import import_bases, require_source_roots


def _loaded() -> list[str]:
    return [name for name in sys.modules if name.split(".")[0] == "ontheloop"]


@contextmanager
def package_from_source() -> Iterator[None]:
    held = {name: sys.modules.pop(name) for name in _loaded()}
    nested = [base for base in import_bases(ROOT, require_source_roots(ROOT)) if base != str(ROOT)]
    try:
        with patch.object(sys, "path", [*nested, *sys.path]):
            yield
    finally:
        for name in _loaded():
            del sys.modules[name]
        sys.modules.update(held)
