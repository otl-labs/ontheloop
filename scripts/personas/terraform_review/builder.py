"""The terraform_plan_reviewer input provider (docs/contracts/personas/terraform_plan_reviewer.yaml; Decision 317 cl.4).

Pure: no network and no token. The digest and the planned root's file texts arrive as prepared data; comments leave
through the static screen's own lexer, so what the screen calls a comment is what the reviewer never sees. The plan's
purpose is read at base_root, the trusted main checkout, never from the pull request's copy. Lives outside the persona
image's build.copy.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

import yaml

from scripts.ci import terraform_hcl_lexer
from scripts.personas import materialise
from scripts.personas.materialise import Unusable
from src.persona_backends.read_input import READ_CAP_BYTES

CONTRACT = "docs/contracts/personas/terraform_plan_reviewer.yaml"
PERSONA = "terraform_plan_reviewer"
UPSTREAM = ".github/workflows/terraform-plan-trusted.yml"
PREPARED = Path("prepared") / "terraform-review.json"
CONTEXT_LINES = 10
CHANGE_CAP = 256 * 1024
PURPOSE_FIELDS = ("intent", "scope", "acceptance_criteria")
NO_CHANGE = "(no Terraform code change is left once comments are removed)"


class _Spans(terraform_hcl_lexer._Lexer):  # noqa: SLF001 -- the screen's own reading of a comment, never a second one
    """The lexer, also recording where each token sits: text outside every token is a comment or blank.

    A string is kept whole except inside each ${ }, where only that expression's own tokens are.
    """

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.kept = [" " if ch != "\n" else ch for ch in text]
        self.interpolations: list[tuple[int, int]] = []

    def tokens(self, in_interp: bool = False, nested: bool = False) -> list[terraform_hcl_lexer.Token]:
        begin = self.i
        out = super().tokens(in_interp, nested)
        if in_interp:
            self.interpolations.append((begin, self.i))
        return out

    def _keep(self, begin: int) -> None:
        self.kept[begin : self.i] = self.t[begin : self.i]

    def _word(self, kind: str, belongs: Any) -> terraform_hcl_lexer.Token:
        begin = self.i
        token = super()._word(kind, belongs)
        self._keep(begin)
        return token

    def _punct(self) -> terraform_hcl_lexer.Token:
        begin = self.i
        token = super()._punct()
        self._keep(begin)
        return token

    def _string(self, nested: bool) -> terraform_hcl_lexer.Token:
        begin, outer, self.interpolations = self.i, self.interpolations, []
        token = super()._string(nested)
        inside = [(start, self.kept[start:end]) for start, end in self.interpolations]
        self._keep(begin)
        for start, kept in inside:
            self.kept[start : start + len(kept)] = kept
        self.interpolations = outer
        return token


def strip_comments(text: str) -> str:
    """The file's text without comments; a line that held only a comment goes too. LexRefusal as the screen raises it."""
    terraform_hcl_lexer.lex(text)
    spans = _Spans(text)
    spans.tokens()
    lines = zip(text.split("\n"), "".join(spans.kept).split("\n"), strict=True)
    return "\n".join(bare.rstrip() for full, bare in lines if bare.strip() or not full.strip())


def _bare(path: str, text: str | None) -> list[str]:
    if text is None:
        return []
    try:
        return strip_comments(text).split("\n")
    except terraform_hcl_lexer.LexRefusal as exc:
        raise Unusable("input_unusable", f"{path} line {exc.line} cannot be read without its comments ({exc.rule})") from exc


def code_change(files: list[dict[str, Any]]) -> str:
    """One block per changed file: its status and the comment-free lines that changed, with context."""
    blocks: list[str] = []
    for item in sorted(files, key=lambda f: str(f["path"])):
        before, after = item.get("before"), item.get("after")
        lines = difflib.unified_diff(_bare(item["path"], before), _bare(item["path"], after), n=CONTEXT_LINES, lineterm="")
        body = list(lines)[2:]
        if body:
            status = "added" if before is None else "deleted" if after is None else "modified"
            blocks.append("\n".join([f"=== {item['path']} ({status}) ===", *body]))
    text = "\n".join(blocks) or NO_CHANGE
    if len(text.encode("utf-8")) > CHANGE_CAP:
        raise Unusable("input_unusable", f"the Terraform code change is over the {CHANGE_CAP} byte cap")
    return text


def purpose(base: Path, plan_paths: list[str]) -> str:
    """The intent, scope and acceptance criteria of main's copy of the changed plan; empty when main holds none."""
    path = base / plan_paths[0] if plan_paths else None
    if path is None or not path.is_file():
        return ""
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise Unusable("input_unusable", f"main's copy of {plan_paths[0]} is unreadable") from exc
    kept = {k: doc[k] for k in PURPOSE_FIELDS if k in doc} if isinstance(doc, dict) else {}
    return yaml.safe_dump(kept, sort_keys=False, width=120, allow_unicode=True) if kept else ""


def fields(digest: str, files: list[dict[str, Any]], plan_purpose: str) -> dict[str, Any]:
    shown = {"terraform_digest": digest, "terraform_change": code_change(files), "plan_purpose": plan_purpose}
    for name, text in shown.items():
        for number, line in enumerate(text.split("\n"), 1):
            if len(f"{number}: {line}\n".encode()) > READ_CAP_BYTES:
                raise Unusable("input_unusable", f"line {number} of {name} is longer than one read can show")
    return {"plan": "", **shown}


def _provide(root: Path, ctx: dict[str, Any]) -> dict[str, Any]:
    try:
        doc = json.loads(PREPARED.read_text(encoding="utf-8"))
        digest, files = doc["digest"], doc["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Unusable("input_incomplete", "the trusted plan run's hand-over was not prepared") from exc
    return fields(digest, files, purpose(ctx["base_root"], ctx["plan_paths"]))


def route_run(resolution: dict[str, Any], run: dict[str, Any], repo: str, token: str | None) -> int:
    """The trusted plan run's route step; route.py reaches it here because the registry binds the persona to this module."""
    from scripts.personas.terraform_review import handover  # noqa: PLC0415 - it imports this module

    return handover.route_run(resolution, run, repo, token)


materialise.PROVIDERS[PERSONA] = _provide
