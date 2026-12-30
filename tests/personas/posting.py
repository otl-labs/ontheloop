"""Both steps of the posting job over one work folder: work out what to post, then check and post it.

A POST goes through resolve_pr.request too, the seam these tests patch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest import mock

from scripts.personas import github_client, post_verdict, resolve_pr, verdict_poster


def _through_the_seam(*args: Any, **kwargs: Any) -> Any:
    return resolve_pr.request(*args, **kwargs)


@mock.patch.object(github_client, "request", _through_the_seam)
def post_all(root: Path, work: Path, repo: str, read_token: str | None) -> list[str]:
    doc = json.loads(json.dumps(post_verdict.to_post(root, work, repo, read_token)))
    resolution = json.loads((work / "prepared" / "resolution.json").read_text(encoding="utf-8"))
    return verdict_poster.post(repo, *verdict_poster.checked(doc, resolution["head_sha"]), sleep=lambda seconds: None)


@mock.patch.object(github_client, "request", _through_the_seam)
def run_steps() -> int:
    """The exit code of the two verbs in the current folder; the second runs only when the first passed, as in the job."""
    return post_verdict.main([]) or verdict_poster.main([])
