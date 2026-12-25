"""One plan scope row (ScopeEntry) and the shape rules of a declared folder move (rec-6324).

A Delete row on a folder may carry moved_to (the folder the files move to) and old_path_kept_in (files that may still
name the old folder after the move); the scope check reads them through scripts.checks.verification.directory_moves.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_serializer

from scripts.paths import current

ScopeAction = Literal["Create", "Modify", "Delete"]
_GLOB_CHARS = ("*", "?", "[")


def _first_party_module(name: str) -> str:
    # Lazy: the merge gate loads this schema in a tree that holds scripts/roadmap but not scripts/checks.
    from scripts.checks._source_roots import require_source_roots  # noqa: PLC0415

    known = {r.name for r in require_source_roots(current().project_root)} | {"tests"}
    head, *rest = name.split(".")
    if head not in known or not rest or not all(p.isascii() and p.isidentifier() for p in rest):
        raise ValueError(f"{name!r} is not a first-party module of {sorted(known)}")
    return name


class ScopeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file: str = Field(min_length=1)
    action: ScopeAction
    purpose: str = Field(min_length=1)
    new_imports: list[Annotated[str, AfterValidator(_first_party_module)]] = Field(default_factory=list)
    moved_to: str | None = None
    old_path_kept_in: list[str] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _omit_unset_optionals(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in ("new_imports", "moved_to", "old_path_kept_in"):
            if not data.get(key):
                data.pop(key, None)
        return data


def _unsafe_folder(folder: str) -> bool:
    return not folder or folder.startswith("/") or ".." in folder.split("/") or any(c in folder for c in _GLOB_CHARS)


def scope_move_errors(rows: list[ScopeEntry]) -> list[str]:
    errors: list[str] = []
    create_files = {r.file for r in rows if r.action == "Create"}
    for row in rows:
        if row.moved_to is None:
            if row.old_path_kept_in:
                errors.append(f"scope row {row.file!r}: old_path_kept_in needs moved_to")
            continue
        src, dst = row.file, row.moved_to
        if row.action != "Delete" or not src.endswith("/"):
            errors.append(f"scope row {src!r}: moved_to needs a Delete row on a folder (path ending in /)")
        if not dst.endswith("/"):
            errors.append(f"scope row {src!r}: moved_to {dst!r} must end in /")
        for folder in (src, dst):
            if _unsafe_folder(folder):
                errors.append(f"scope row {src!r}: folder {folder!r} must be relative, with no .. part or glob character")
        if src == dst or src.startswith(dst) or dst.startswith(src):
            errors.append(f"scope row {src!r}: folders {src!r} and {dst!r} must not be equal or nested")
        if dst not in create_files:
            errors.append(f"scope row {src!r}: moved_to {dst!r} needs a Create row whose file is {dst!r}")
        for kept in row.old_path_kept_in:
            if kept.endswith("/") or any(c in kept for c in _GLOB_CHARS):
                errors.append(f"scope row {src!r}: old_path_kept_in entry {kept!r} must be a file path with no glob character")
    return errors


def raise_scope_move_errors(rows: list[ScopeEntry]) -> None:
    errors = scope_move_errors(rows)
    if errors:
        raise ValueError("; ".join(errors))
