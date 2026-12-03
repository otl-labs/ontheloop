"""Project settings schema and loader (rec-5581; Decision 224 cl.3 precedence).

scripts.settings.schema validates the tracked settings file and each clone file against the registry rows;
scripts.settings.loader resolves a setting with its winning layer. Stdlib, PyYAML and scripts.paths only: this
package moves into ontheloop with scripts/paths (Decision 292 cl.5). Nothing here reads a file at import.
"""

from scripts.settings.loader import SUBSTRATES, Resolved, Settings, load
from scripts.settings.schema import SettingsError, validate_document

__all__ = ["SUBSTRATES", "Resolved", "Settings", "SettingsError", "load", "validate_document"]
