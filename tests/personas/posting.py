"""The three steps of the posting job over one work folder: work out what to post, add the gate, then check and post it.

A POST goes through resolve_pr.request too, the seam these tests patch.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from unittest import mock

from scripts.personas import gate_check, github_client, post_verdict, resolve_pr, verdict_poster

# run.py pins the project root for every verb; these helpers call the verbs without it.
PINNED = {"OTL_PROJECT_ROOT": str(Path(__file__).resolve().parents[2])}


def _through_the_seam(*args: Any, **kwargs: Any) -> Any:
    return resolve_pr.request(*args, **kwargs)


@mock.patch.dict(os.environ, PINNED)
@mock.patch.object(github_client, "request", _through_the_seam)
def post_all(root: Path, work: Path, repo: str, read_token: str | None) -> list[str]:
    doc = json.loads(json.dumps(post_verdict.to_post(root, work, repo, read_token)))
    doc = json.loads(json.dumps(gate_check.added(doc, work, repo, read_token)))
    resolution = json.loads((work / "prepared" / "resolution.json").read_text(encoding="utf-8"))
    return verdict_poster.post(repo, *verdict_poster.checked(doc, resolution["head_sha"]), sleep=lambda seconds: None)


@mock.patch.dict(os.environ, PINNED)
@mock.patch.object(github_client, "request", _through_the_seam)
def run_steps() -> int:
    """The exit code of the three verbs in the current folder; each runs only when the one before it passed, as in the job."""
    return post_verdict.main([]) or gate_check.main([]) or verdict_poster.main([])
