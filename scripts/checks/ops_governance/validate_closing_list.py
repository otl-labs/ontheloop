"""Closing-list check (docs/contracts/recommendation-relevance.yaml closing_lists).

A pull request that touches the closing-list folder adds exactly one list and changes nothing else, and that list has the
contract's shape: at most the limit of recs, Low and Medium only, none that reads as security work and no value that may not be
public. A list on main never changes, because its approval was for the words it held.
"""

from __future__ import annotations

from scripts.checks import _common, registry
from scripts.checks._enforces import enforces
from scripts.closing_list import document, private
from scripts.session.merge_checks import CLOSING_LIST_RE

LABEL = "Closing list"
NEW = ("A", "??")


def problems(rows: list[tuple[str, str]], one_change: bool = True) -> list[str]:
    """What is wrong with the diff's closing lists; one_change is false for a push, whose diff can hold several merges."""
    folder = document.folder()
    rows = [(status, path.lstrip('"')) for status, path in rows]  # git quotes a path with unusual characters
    lists = [(status, path) for status, path in rows if path.startswith(folder)]
    if not lists:
        return []
    out = [f"{p}: not a <date>.yaml directly under {folder}" for _, p in lists if not CLOSING_LIST_RE.fullmatch(p)]
    out += [
        f"{p}: a list on main never changes; add a new one" for s, p in lists if s not in NEW and CLOSING_LIST_RE.fullmatch(p)
    ]
    if one_change and len(lists) > 1:
        out.append(f"{len(lists)} closing-list paths in one pull request, not one")
    others = sorted({p for _, p in rows if not p.startswith(folder)})
    if one_change and others:
        out.append(f"a closing list travels alone, but the pull request also changes {others[0]}")
    for status, path in lists:
        match = CLOSING_LIST_RE.fullmatch(path)
        if match and status in NEW and (_common.ROOT / path).is_symlink():
            out.append(f"{path}: a list is a file of its own, not a link")
        elif match and status in NEW:
            try:
                doc = document.parse((_common.ROOT / path).read_text(encoding="utf-8"), match.group(1))
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                out.append(f"{path}: {exc}")
            else:
                out += [f"{path}: {row['id']}: {why}" for row in doc["recs"] for why in private.held(row)]
    return out


@registry.register("validate_closing_list", owner="platform")
@enforces(
    "otl-339#c2",
    why="A closing list publishes the text of its recs for good and is approved as it stands, so it holds only recs that may "
    "be public, travels alone and never changes after the merge.",
)
def validate_closing_list(failed: list[str]) -> None:
    """Fail a pull request whose closing list breaks the contract."""
    print("\n=== Closing list ===")
    rows = _common.get_status_aware_diff()
    registry.examined(sum(path.startswith(document.folder()) for _, path in rows), unit="closing_list_paths")
    found = problems(rows, one_change=_common.push_context_base() is None)
    for line in found:
        print(f"  FAIL: {line}")
    if found:
        failed.append(LABEL)
    else:
        print("  PASS")
