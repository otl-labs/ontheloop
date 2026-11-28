"""Reset sources read from origin/main history: selection, image digest, projection version, trial subsection, judge tree."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import yaml

from scripts.llm import tier_selection
from scripts.personas.dual_run import gitio, registration

PROJECTION = "scripts/persona_contracts/findings.py"
IMAGE = "config/persona_image.yaml"
IMPLEMENT = ".claude/commands/implement.md"
JUDGE_DIR = "scripts/personas/dual_run"
CONFIG = "docs/contracts/project-configuration.yaml"
INFERENCE = "docs/contracts/inference-provider.yaml"
GIT_OPS = "docs/contracts/git-ops.yaml"
WATCHED = [CONFIG, INFERENCE, IMAGE, PROJECTION, IMPLEMENT, JUDGE_DIR, registration.PATH]
HEADING = "### Dual-run head review (T4.28 c5 trial)"
_VERSION = re.compile(r"^PROJECTION_VERSION\s*=\s*(\d+)", re.M)


def subsection_sha(text: str | None) -> str | None:
    """sha256 of the trial subsection: its heading line up to the next markdown heading."""
    if not text or HEADING not in text:
        return None
    body = text.split(HEADING, 1)[1]
    end = re.search(r"^#", body, re.M)
    section = HEADING + (body[: end.start()] if end else body)
    return hashlib.sha256(section.encode("utf-8")).hexdigest()


def _yaml(text: str | None) -> dict[str, Any]:
    try:
        doc = yaml.safe_load(text) if text else None
    except yaml.YAMLError:
        return {}
    return doc if isinstance(doc, dict) else {}


def selection_at(git: gitio.Git, rev: str, persona: str) -> str:
    """thinking/effort the code_reviewer primary resolves to at a commit; a raise is the typed value selection_error."""
    try:
        chosen = tier_selection.resolve(
            persona,
            "primary",
            inference_provider=_yaml(gitio.show(git, rev, INFERENCE)),
            project_configuration=_yaml(gitio.show(git, rev, CONFIG)),
        )
    except (tier_selection.TierSelectionError, KeyError, TypeError, ValueError, AttributeError):
        return "selection_error"
    return f"{chosen.thinking}/{chosen.effort}"


def fingerprint(git: gitio.Git, rev: str, persona: str) -> dict[str, Any]:
    projection = _VERSION.search(gitio.show(git, rev, PROJECTION) or "")
    return {
        "selection": selection_at(git, rev, persona),
        "image_digest": _yaml(gitio.show(git, rev, IMAGE)).get("digest"),
        "projection_version": projection.group(1) if projection else None,
        "trial_subsection": subsection_sha(gitio.show(git, rev, IMPLEMENT)),
        "judge_tree": gitio.tree_hash(git, rev, JUDGE_DIR),
    }


def main_resets(git: gitio.Git, persona: str) -> list[float]:
    """Epochs of main commits after which a watched source's fingerprint differs from the previous commit's."""
    out: list[float] = []
    prev: dict[str, Any] | None = None
    for sha, epoch in gitio.commits(git, WATCHED):
        now = fingerprint(git, sha, persona)
        if prev is not None and now != prev:
            out.append(float(epoch))
        prev = now
    return out


def advisory_from_text(text: str | None, persona: str) -> str:
    """enabled, disabled or bad: gates.<persona>.advisory_runs, read by the rule scripts.personas.route.advisory_state uses."""
    settings = _yaml(text).get("settings")
    if not isinstance(settings, list):
        return "bad"
    rows = [r for r in settings if isinstance(r, dict) and r.get("id") == f"gates.{persona}.advisory_runs"]
    if not rows:
        return "enabled"
    if len(rows) > 1:
        return "bad"
    defaults = rows[0].get("defaults")
    local = defaults.get("local") if isinstance(defaults, dict) else None
    cloud = defaults.get("cloud") if isinstance(defaults, dict) else None
    if local != cloud or type(local) is not str or local not in ("enabled", "disabled"):
        return "bad"
    return local


def advisory_reader(git: gitio.Git, persona: str):  # type: ignore[no-untyped-def]
    """advisory_at(epoch): the state at the main commit current when a run was created (cached per commit)."""
    cache: dict[str, str] = {}

    def at(epoch: float) -> str:
        sha = (git("log", "-1", "--format=%H", f"--until={int(epoch)}", gitio.REF, "--", CONFIG) or "").strip()
        if not sha:
            return "enabled"
        if sha not in cache:
            cache[sha] = advisory_from_text(gitio.show(git, sha, CONFIG), persona)
        return cache[sha]

    return at


def branch_prefixes(git: gitio.Git) -> tuple[str, ...]:
    doc = _yaml(gitio.show(git, gitio.REF, GIT_OPS))
    value = (
        (doc.get("branching_topology") or {}).get("agent_branch_prefixes")
        if isinstance(doc.get("branching_topology"), dict)
        else None
    )
    return tuple(p for p in value if isinstance(p, str)) if isinstance(value, list) else ()
