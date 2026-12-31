"""The text-search form of a dec id, for a reader that finds one inside its own grammar (rec-6743; otl-294#c7).

It says where an id stands. What an id is stays with id_grammar in docs/contracts/decision-entry.yaml, and
scripts.decisions.ids reads one.
"""

from __future__ import annotations

DEC_ID_TEXT = r"dec-\d+"
