"""Point scripts.checks._common.ROOT at a throwaway git worktree that holds no project settings file.

use_project() refuses such a root, so tests that drive validation_result's real writers against a scratch worktree use
this instead. On exit the module attribute is removed again, so ROOT goes back to resolving lazily; assigning a saved
value back would pin the real root for every later test on the worker.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from scripts.checks import _common


@contextmanager
def worktree_root(path: Path) -> Iterator[Path]:
    with mock.patch.object(_common, "ROOT", path):
        yield path
