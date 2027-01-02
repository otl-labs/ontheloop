"""Read one rec's Decision 201 acceptance verdict from a main push run of ci.yml (rec-6379).

Read-only adapter: it downloads the three trailer artifacts the run kept (github-actions-evidence.yaml
artifact_uploads), rejoins them with rec_trailer_acceptance.rejoin exactly as the trailer-closure job does and returns
the rec's record and closing sha, or a named refusal. It never raises on a GitHub or archive failure, never computes a
verdict and never writes.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from typing import Any, Optional, Protocol

import yaml

from scripts import github_repository
from scripts.ci import trailer_range
from scripts.ops_portal import trailer_rejoin
from scripts.paths import contract

API = "https://api.github.com"
BODY_CAP = 1 << 20
_JOBS = ("trailer-census", "trailer-acceptance-evaluate", "trailer-junit-verdict")


@dataclass(frozen=True)
class RunVerdict:
    record: Optional[dict[str, Any]]
    closing_sha: Optional[str]
    head_sha: Optional[str]
    run_url: str
    refusal: Optional[str]


class Transport(Protocol):
    def get_json(self, url: str) -> tuple[int, Any]: ...

    def get_archive(self, url: str) -> tuple[int, bytes]: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        return None


class UrllibTransport:
    def __init__(self, token: str) -> None:
        self._token = token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "trailer-run-verdict",
        }

    def get_json(self, url: str) -> tuple[int, Any]:
        req = urllib.request.Request(url, headers=self._headers())  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
                return resp.status, json.loads(resp.read(BODY_CAP + 1))
        except urllib.error.HTTPError as exc:
            return exc.code, None

    def get_archive(self, url: str) -> tuple[int, bytes]:
        req = urllib.request.Request(url, headers=self._headers())  # noqa: S310
        try:
            with urllib.request.build_opener(_NoRedirect).open(req, timeout=60) as resp:  # noqa: S310
                return resp.status, resp.read(BODY_CAP + 1)
        except urllib.error.HTTPError as exc:
            location = exc.headers.get("Location")
            if exc.code != 302 or not location or not location.startswith("https://"):
                return exc.code, b""
        signed = urllib.request.Request(location, headers={"User-Agent": "trailer-run-verdict"})  # noqa: S310
        try:
            with urllib.request.urlopen(signed, timeout=60) as resp:  # noqa: S310
                return resp.status, resp.read(BODY_CAP + 1)
        except urllib.error.HTTPError as exc:
            return exc.code, b""


def _upload_rows() -> dict[str, dict[str, Any]]:
    rows = yaml.safe_load(contract("github-actions-evidence.yaml").read_text(encoding="utf-8")).get("artifact_uploads") or []
    census_workflow = next(r["workflow"] for r in rows if r.get("job") == _JOBS[0])
    return {r["job"]: r for r in rows if r.get("workflow") == census_workflow and r.get("job") in _JOBS}


def _workflow() -> str:
    return str(_upload_rows()[_JOBS[0]]["workflow"])


def _artifact_names(run_id: int) -> dict[str, str]:
    rows = _upload_rows()
    return {job: str(rows[job]["artifact"]).replace("${{ github.run_id }}", str(run_id)) for job in _JOBS}


def _refuse(run_url: str, why: str, head_sha: Optional[str] = None) -> RunVerdict:
    return RunVerdict(None, None, head_sha, run_url, why)


def _newest(artifacts: list[dict[str, Any]], name: str) -> Optional[dict[str, Any]]:
    live = [a for a in artifacts if a.get("name") == name and not a.get("expired")]
    return max(live, key=lambda a: str(a.get("created_at") or "")) if live else None


def _document(archive: bytes) -> Any:
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        members = [n for n in zf.namelist() if n.endswith(".json")]
        if len(members) != 1:
            raise ValueError(f"archive holds {len(members)} .json members, expected 1")
        with zf.open(members[0]) as handle:
            raw = handle.read(BODY_CAP + 1)
    if len(raw) > BODY_CAP:
        raise ValueError("archive member over the size cap")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("archive document is not a JSON object")
    return doc


def _fetch_doc(transport: Transport, repo: str, artifact: dict[str, Any]) -> dict[str, Any]:
    status, body = transport.get_archive(f"{API}/repos/{repo}/actions/artifacts/{int(artifact['id'])}/zip")
    if status != 200:
        raise ValueError(f"artifact {artifact['name']} download answered {status}")
    if not body or len(body) > BODY_CAP:
        raise ValueError(f"artifact {artifact['name']} body empty or over the size cap")
    return _document(body)


def read_run_verdict(
    rec_id: str, run_id: int, *, repo: Optional[str] = None, transport: Optional[Transport] = None
) -> RunVerdict:
    try:
        repo = repo or github_repository.full_name()
    except github_repository.RepositoryUnknown as exc:
        return _refuse("", str(exc))
    run_url = f"https://github.com/{repo}/actions/runs/{run_id}"
    if transport is None:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            return _refuse(run_url, "no GitHub token")
        transport = UrllibTransport(token)
    try:
        return _read(rec_id, run_id, repo, run_url, transport)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile) as exc:
        return _refuse(run_url, f"GitHub read failed: {type(exc).__name__}: {exc}")


def _read(rec_id: str, run_id: int, repo: str, run_url: str, transport: Transport) -> RunVerdict:
    status, run = transport.get_json(f"{API}/repos/{repo}/actions/runs/{run_id}")
    if status != 200 or not isinstance(run, dict):
        return _refuse(run_url, f"GitHub read failed: run {run_id} answered {status}")
    head_sha = run.get("head_sha")
    status, repo_doc = transport.get_json(f"{API}/repos/{repo}")
    default = repo_doc.get("default_branch") if status == 200 and isinstance(repo_doc, dict) else None
    if not default:
        return _refuse(run_url, f"cannot read {repo}'s default branch", head_sha)
    run_repo = (run.get("repository") or {}).get("full_name")
    if not (
        run.get("path") == _workflow()
        and run.get("event") == "push"
        and run_repo == repo
        and run.get("head_branch") == default
    ):
        return _refuse(run_url, f"run {run_id} is not a push run of ci.yml on {repo}'s default branch {default}", head_sha)
    status, listing = transport.get_json(f"{API}/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100")
    if status != 200 or not isinstance(listing, dict):
        return _refuse(run_url, f"GitHub read failed: artifact list answered {status}", head_sha)
    artifacts = listing.get("artifacts") or []
    names = _artifact_names(run_id)
    census = _newest(artifacts, names["trailer-census"])
    verdict = _newest(artifacts, names["trailer-acceptance-evaluate"])
    if census is None or verdict is None:
        why = f"trailer artifacts for run {run_id} are expired or absent; re-run {run_url} so the gate decides again"
        return _refuse(run_url, why, head_sha)
    junit = _newest(artifacts, names["trailer-junit-verdict"])
    census_doc = _fetch_doc(transport, repo, census)
    verdict_doc = _fetch_doc(transport, repo, verdict)
    junit_doc = _fetch_doc(transport, repo, junit) if junit else None
    if rec_id not in (census_doc.get("ids") or []):
        return _refuse(run_url, f"rec {rec_id} is not named in run {run_id}'s trailer census", head_sha)
    closing_sha = _closing_sha(census_doc, rec_id, str(head_sha))
    if closing_sha is None:
        covers = census_doc.get("covers")
        why = (
            f"run {run_id} does not bind {rec_id}'s junit verdict (covers={covers}); find its covering run with "
            "bin/venv-python -m scripts.ci.trailer_range covering --sha <merge sha>"
        )
        return _refuse(run_url, why, head_sha)
    records = trailer_rejoin.rejoin(census_doc, verdict_doc, junit_doc)
    record = records.get(rec_id)
    if record is None:
        return _refuse(run_url, f"no clean verdict record for {rec_id} in run {run_id}", head_sha)
    return RunVerdict(record, closing_sha, head_sha, run_url, None)


def _closing_sha(census_doc: dict[str, Any], rec_id: str, head: str) -> Optional[str]:
    saved = os.environ.pop("GITHUB_STEP_SUMMARY", None)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            groups = trailer_range.close_groups(census_doc, head)
    finally:
        if saved is not None:
            os.environ["GITHUB_STEP_SUMMARY"] = saved
    return next((sha for sha, group in groups if rec_id in group), None)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read one rec's verdict record from a main push run of ci.yml")
    parser.add_argument("--rec", required=True)
    parser.add_argument("--run", required=True, type=int)
    args = parser.parse_args(argv)
    result = read_run_verdict(args.rec, args.run)
    print(json.dumps(asdict(result), sort_keys=True))
    return 0 if result.refusal is None else 1


if __name__ == "__main__":
    sys.exit(main())
