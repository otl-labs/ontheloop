"""validate_plan_documents' render-refusal leg: an added or changed sidecar the approval run would refuse (rec-5692).

Kept out of validate_plan_documents.py so every branch is covered by this module's own mirror test. The tldr sits
outside both digests, so only a read of the changed sidecar catches one edited after the wording check's PASS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.roadmap import approved_words

_MIN_SCHEMA_VERSION = 5


def refusals(plan_name: str, slug: str, root: Path) -> list[str]:
    """One message when the slug's sidecar is refused by render; [] when renderable, missing or unreadable."""
    rel = approved_words.sidecar_rel(slug)
    try:
        sidecar = approved_words.parse_sidecar((root / rel).read_text(encoding="utf-8"))
        approved_words.check_renderable(sidecar)
    except (OSError, ValueError, approved_words.ApprovedTextError):
        return []
    except approved_words.RenderRefused as exc:
        return [f"{plan_name}: {rel}: the approval run would refuse to render this sidecar: {exc}"]
    return []


def run(path: Path, doc: Any, root: Path, sidecar_slugs: set[str]) -> list[str]:
    """Refusals for a schema_version >= 5 plan whose sidecar the diff adds or changes; [] otherwise."""
    if doc.schema_version < _MIN_SCHEMA_VERSION or doc.slug not in sidecar_slugs:
        return []
    return refusals(path.name, doc.slug, root)
