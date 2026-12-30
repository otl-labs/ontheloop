"""The Terraform plan reviewer's route: the trusted plan run's one artifact, checked, and the .tf files it planned.

Runs in the prepare job's route step when a completed terraform-plan-trusted.yml run is what started the verdict
(Decision 317 cl.2 to cl.4). A run that handed nothing over routes nothing: its own check says why there is no digest.
Anything handed over that does not match this pull request, head and digest hash is refused: nothing is prepared, the route
stays, and the check reads as a failed review rather than silence. Data only: GH_TOKEN reads, nothing executed. Lives
outside the persona image's build.copy.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Any

import yaml

from scripts.llm import tier_selection
from scripts.personas import execute, resolve_pr, route
from scripts.personas.terraform_review import builder

ARTIFACT = "terraform-plan-reviewer-digest"
MEMBERS = {"digest.txt", "binding.json"}
BINDING = {"pr", "head_sha", "plan_sha256", "digest_sha256"}
HEX64 = re.compile(r"[0-9a-f]{64}")
ROOT = "terraform/personal/"
BODY_CAP = 4 * 1024 * 1024
PROVIDER = execute.ROOT / "docs/contracts/inference-provider.yaml"
JOB_ROLE = "warm_fetched_escape_hatch"


class Refused(Exception):
    """The hand-over is unreadable or is not this head's: the review fails, it is never skipped."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _archive(repo: str, artifact_id: int, token: str | None) -> bytes:
    """The artifact's zip. GitHub answers with a signed storage address, which is asked without the token."""
    url = f"{resolve_pr.API}/repos/{repo}/actions/artifacts/{artifact_id}/zip"
    asked = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": "persona-verdict"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(asked, timeout=60) as resp:  # noqa: S310 - fixed https host
            raise Refused(f"the artifact answered {resp.status}, not a redirect")
    except urllib.error.HTTPError as exc:
        location = exc.headers.get("Location") or ""
        if exc.code != 302 or not location.startswith("https://"):
            raise Refused(f"the artifact answered {exc.code}") from exc
    with urllib.request.urlopen(location, timeout=60) as resp:  # noqa: S310 - https checked above
        return resp.read(BODY_CAP + 1)


def newest(rows: list[dict[str, Any]], started: str) -> int | None:
    """The id of the attempt's own hand-over; one an earlier attempt left behind is older than the attempt's start."""
    ids = [
        int(r["id"])
        for r in rows
        if r.get("name") == ARTIFACT and not r.get("expired") and str(r.get("created_at") or "") >= started
    ]
    return max(ids, default=None)


def unpack(archive: bytes, number: int, head_sha: str) -> tuple[str, dict[str, Any]]:
    """(digest, binding) of an archive that holds exactly this pull request's digest for this head; else Refused."""
    if len(archive) > BODY_CAP:
        raise Refused("the archive is over its size cap")
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            if {i.filename for i in zf.infolist()} != MEMBERS or sum(i.file_size for i in zf.infolist()) > BODY_CAP:
                raise Refused("the archive does not hold exactly the digest and its binding")
            digest, binding = zf.read("digest.txt"), json.loads(zf.read("binding.json"))
        text = digest.decode("utf-8")
    except (zipfile.BadZipFile, ValueError) as exc:
        raise Refused("the archive is unreadable") from exc
    if not isinstance(binding, dict) or set(binding) != BINDING or not HEX64.fullmatch(str(binding["plan_sha256"])):
        raise Refused("the binding is malformed")
    if binding["pr"] != number or binding["head_sha"] != head_sha:
        raise Refused("the digest belongs to another pull request or head")
    if binding["digest_sha256"] != hashlib.sha256(digest).hexdigest():
        raise Refused("the digest does not match its hash")
    return text, binding


def _text(repo: str, path: str, ref: str, token: str | None) -> str | None:
    status, raw = resolve_pr.request(
        "GET", f"/repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}", token, accept="application/vnd.github.raw+json"
    )
    if status == 404:
        return None
    if status != 200:
        raise Refused(f"{path} answered {status}")
    return raw.decode("utf-8")


def code_files(
    repo: str, files: list[dict[str, Any]], merge_base: str, head_sha: str, token: str | None
) -> list[dict[str, Any]]:
    """Each changed .tf file of the planned root with its text before and after; a renamed file keeps its earlier text."""
    out = []
    for item in files:
        name, old = str(item.get("filename")), str(item.get("previous_filename") or item.get("filename"))
        if not any(p.startswith(ROOT) and p.endswith(".tf") for p in (name, old)):
            continue
        before = None if item.get("status") == "added" else _text(repo, old, merge_base, token)
        after = None if item.get("status") == "removed" else _text(repo, name, head_sha, token)
        out.append({"path": name, "before": before, "after": after})
    return out


def prepare(resolution: dict[str, Any], run: dict[str, Any], repo: str, token: str | None) -> dict[str, Any]:
    """The routes document of this run: no route when nothing was handed over, no binding when it was refused."""
    doc: dict[str, Any] = {"routes": [], "plan_paths": [], "trusted_plan": True}
    try:
        listed = resolve_pr.get_json(f"/repos/{repo}/actions/runs/{int(run['id'])}/artifacts?per_page=100", token)
        artifact = newest(listed["artifacts"], str(run["run_started_at"]))
        if artifact is None:
            return doc
        doc["routes"] = [builder.PERSONA]
        if tier_selection.first_role(builder.PERSONA, yaml.safe_load(PROVIDER.read_text(encoding="utf-8"))) != JOB_ROLE:
            raise Refused("the reviewer's first role is not the one run-fallback runs")
        if not resolution["allowlisted"]:
            return doc
        head_sha = resolution["head_sha"]
        digest, binding = unpack(_archive(repo, artifact, token), int(resolution["number"]), head_sha)
        files, unknown, merge_base = route.changed_files(repo, resolution["base_ref"], head_sha, token)
        if unknown or not merge_base:
            raise Refused("the change's file list is incomplete")
        doc["plan_paths"] = [str(f["filename"]) for f in route.plan_files(files)]
        body = {"digest": digest, "files": code_files(repo, files, merge_base, head_sha, token)}
    except (Refused, RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"PERSONA-VERDICT terraform hand-over refused: {type(exc).__name__}: {exc}")
        return {**doc, "routes": [builder.PERSONA]}
    builder.PREPARED.write_text(json.dumps(body, sort_keys=True), encoding="utf-8")
    return {**doc, "binding": binding}


def route_run(resolution: dict[str, Any], run: dict[str, Any], repo: str, token: str | None) -> int:
    doc = prepare(resolution, run, repo, token)
    route.ROUTES.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    print(f"PERSONA-VERDICT routes={len(doc['routes'])} {' '.join(doc['routes'])}".rstrip() + " (trusted Terraform plan)")
    keyed = "true" if doc["routes"] else "false"
    resolve_pr.write_output(routes=str(len(doc["routes"])), fixture="false", fallback_drill="false", keyed=keyed)
    return 0
