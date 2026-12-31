# mypy reads this file for the old name, which __init__.py serves at run time; it goes with the alias.
from ontheloop.paths.roles import *  # noqa: F403
from ontheloop.paths.roles import _LOADER as _LOADER
