"""Whether the interpreter has the ontheloop package installed (Decision 292 cl.3, rec-6815). Stdlib only.

Without the install, `import ontheloop` binds the root ontheloop/ content folder as an empty namespace package, and the
failure is an AttributeError or ModuleNotFoundError far from the cause.
"""

from __future__ import annotations

import importlib.util
import sys

PACKAGE = "packages/ontheloop-py"
# Decision 292 cl.4: this repository installs both, in every environment that installs its requirements files.
EXTRAS = "[aws,github]"
MESSAGE = (
    "ERROR: the ontheloop package is not installed for {python}.\n"
    "  In a session: bash bin/sync-deps.sh\n"
    f"  In a CI job: install a set other than uv with scripts/ci/install_python.py, which adds {PACKAGE}."
)


def package_installed() -> bool:
    spec = importlib.util.find_spec("ontheloop")
    return spec is not None and spec.origin is not None


def require_package() -> None:
    if not package_installed():
        print(MESSAGE.format(python=sys.executable), file=sys.stderr)
        sys.exit(1)
