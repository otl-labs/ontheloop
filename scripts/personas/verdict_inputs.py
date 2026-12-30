"""The posting job's own inputs: the pull request, its commits and the personas that apply, read from GitHub and main.

The resolution and routing that started the run, worked out again by the same code when the results are posted, in the
posting job's own prepared/ folder. A result file carries what its persona returned.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from scripts.personas import execute, materialise, rescout, resolve_pr, route, shown_text
from src.persona_hosts import image_pin

BINDING_PREFIX = "<!-- persona-verdict-binding v1 "
RESULT_DIRS = ("results", "results-fallback")
TRIES = 3


def ran() -> frozenset[str]:
    """The names of the result files that came back; route only tests the personas it works out itself against them."""
    return frozenset(path.stem for name in RESULT_DIRS for path in Path(name).glob("*.json"))


def refused(work: Path, routes_doc: dict[str, Any], route_id: str) -> bool:
    """True when the trusted plan run's hand-over, or the input it makes, could not be read again."""
    if not routes_doc.get("trusted_plan"):
        return False
    return not routes_doc.get("binding") or not (work / "prepared" / f"input-{route_id}.json").is_file()


def _all_read(what: str) -> None:
    if resolve_pr.FAILED_READS:
        raise RuntimeError(f"{len(resolve_pr.FAILED_READS)} GitHub reads failed while {what}")


def _same_attempt(run: dict[str, Any], repo: str, token: str | None) -> None:
    now = resolve_pr.get_json(f"/repos/{repo}/actions/runs/{int(run['id'])}", token).get("run_attempt")
    if now != run.get("run_attempt"):
        raise RuntimeError("the trusted plan run was run again; its new attempt gets its own review")


def work_out(root: Path, repo: str, token: str | None, sleep: Callable[[float], None] = time.sleep) -> None:
    """Resolve and route this run's trigger into prepared/ of the current folder, which must not exist yet.

    A pull request that closed or merged on the same head still gets the checks of a run that has results, and an approved
    override. Without either it gets none. A read that still fails raises, so nothing is posted; a trusted plan run's reads
    end as refused() says."""
    resolve_pr.RESOLUTION.parent.mkdir()
    event = route._event()  # noqa: SLF001 -- the one event reader
    came_back = ran()
    run = event.get("workflow_run") or {}
    closed = bool(came_back) or run.get("event") == "workflow_dispatch"
    resolve_pr.FAILED_READS.clear()
    resolution = resolve_pr.resolve(event, repo, token, closed=closed)
    _all_read("resolving the pull request")
    resolve_pr.RESOLUTION.write_text(json.dumps(resolution, sort_keys=True), encoding="utf-8")
    for left in range(TRIES - 1, -1, -1):
        route.work_out(resolution, repo, token, came_back)
        doc = json.loads(route.ROUTES.read_text(encoding="utf-8"))
        if not doc.get("trusted_plan"):
            _all_read("working out what applies")
        if doc.get("binding"):
            with tempfile.TemporaryDirectory() as empty:
                materialise.materialise(
                    Path(empty),
                    resolve_pr.RESOLUTION.parent,
                    resolution,
                    doc["routes"],
                    doc["plan_paths"],
                    True,
                    base_root=root,
                )
        if not (left and resolution["allowlisted"] and any(refused(Path(), doc, r) for r in doc["routes"])):
            break
        sleep(TRIES - left)
    if doc.get("binding"):
        _same_attempt(run, repo, token)


def with_binding(root: Path, work: Path, route_id: str, binding: Any, text: str | None) -> str | None:
    """The text with its machine line first, clear of the length cap: the hand-over's binding, input hashes, what judged."""
    if not binding:
        return text
    body = json.loads((work / "prepared" / f"input-{route_id}.json").read_text(encoding="utf-8"))
    hashes = {k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in body.items() if isinstance(v, str) and v}
    contract = execute._contract(root, route_id) or {}  # noqa: SLF001 -- the one loader
    judged = {"contract_version": contract.get("contract_version"), "image_digest": image_pin.load_pin(root).digest}
    line = BINDING_PREFIX + shown_text.machine_json({**binding, "input_sha256": hashes, **judged}, sort_keys=True) + " -->"
    return rescout.with_input(text, line)
