"""The path resolver's old name: an alias of ontheloop.paths, for branches opened before the move (Decision 292 cl.5).

It goes on the day scripts/checks/hygiene/_moved_imports.py names. Both names are one module, submodules included: a second
copy would have its own caches and its own use_project.
"""

import sys
import warnings
from typing import TYPE_CHECKING

import ontheloop.paths
from ontheloop.paths import at_ref, contracts, roles, roots

if TYPE_CHECKING:
    from ontheloop.paths import *  # noqa: F403

warnings.warn("scripts.paths is now ontheloop.paths", DeprecationWarning, stacklevel=2)
for _module in (at_ref, contracts, roles, roots):
    sys.modules[f"{__name__}.{_module.__name__.rpartition('.')[2]}"] = _module
sys.modules[__name__] = ontheloop.paths
