"""rec-6379: read_run_verdict reads a main push run's Decision 201 verdict from its trailer artifacts."""

from __future__ import annotations

import email.message
import io
import json
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from ontheloop.paths import use_project
from scripts.ops_portal import trailer_run_verdict as trv
from scripts.ops_portal.closure_gate import HOLDS
from scripts.rec_trailer_acceptance_junit import ROUTE_JUNIT, ROUTE_STATIC
from tests.fixtures.project_root import make_fixture_project

REPO = "otl-labs/ontheloop"
RUN = 777
HEAD = "a" * 40
CLOSING = "b" * 40
RUN_URL = f"https://github.com/{REPO}/actions/runs/{RUN}"
ROOT = Path(__file__).resolve().parents[2]


def _zip(doc: Any, member: str = "doc.json") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(member, json.dumps(doc))
    return buf.getvalue()


def _docs(covers: Any = True, route: str = ROUTE_STATIC, sha: str = "h1") -> tuple[dict, dict]:
    census = {
        "ids": ["rec-1"],
        "covers": covers,
        "sha": HEAD,
        "entries": [{"rec_id": "rec-1", "acceptance_sha256": "h1", "route": route, "closing_sha": CLOSING}],
    }
    verdict = {"records": [{"rec_id": "rec-1", "acceptance_sha256": sha, "verdict": HOLDS, "sha": CLOSING}]}
    return census, verdict


class Fake:
    def __init__(self, census: dict, verdict: dict, *, run: dict | None = None, expired: tuple[str, ...] = ()) -> None:
        self.run = (
            run
            if run is not None
            else {
                "path": trv._workflow(),
                "event": "push",
                "head_branch": "main",
                "head_sha": HEAD,
                "repository": {"full_name": REPO},
            }
        )
        self.archives = {1: _zip(census), 2: _zip(verdict)}
        names = trv._artifact_names(RUN)
        ids = {names["trailer-census"]: 1, names["trailer-acceptance-evaluate"]: 2}
        self.listing = {
            "artifacts": [
                {"name": n, "id": i, "expired": n in expired, "created_at": "2026-12-20T00:00:00Z"} for n, i in ids.items()
            ]
        }
        self.urls: list[str] = []
        self.status = 200
        self.archive_status = 200

    def get_json(self, url: str) -> tuple[int, Any]:
        self.urls.append(url)
        if self.status != 200:
            return self.status, None
        if url.endswith(f"/runs/{RUN}"):
            return 200, self.run
        if url.endswith(REPO):
            return 200, {"default_branch": "main"}
        return 200, self.listing

    def get_archive(self, url: str) -> tuple[int, bytes]:
        self.urls.append(url)
        return self.archive_status, self.archives[int(re.search(r"artifacts/(\d+)/zip", url).group(1))]


def _read(fake: Fake, rec: str = "rec-1") -> trv.RunVerdict:
    return trv.read_run_verdict(rec, RUN, repo=REPO, transport=fake)


def test_holds_record_from_run_artifacts():
    got = _read(Fake(*_docs()))
    assert got.refusal is None and got.record["verdict"] == HOLDS
    assert got.closing_sha == CLOSING and got.head_sha == HEAD and got.run_url == RUN_URL


def test_non_main_push_run_refused():
    for patch in ({"event": "pull_request"}, {"head_branch": "feature"}):
        fake = Fake(*_docs())
        fake.run = fake.run | patch
        got = _read(fake)
        assert got.record is None and "not a push run of ci.yml" in got.refusal
        assert not any("/artifacts" in u for u in fake.urls)


def test_expired_artifacts_refuse_with_rerun():
    census, verdict = _docs()
    names = trv._artifact_names(RUN)
    got = _read(Fake(census, verdict, expired=(names["trailer-census"],)))
    assert "expired or absent" in got.refusal and f"re-run {RUN_URL}" in got.refusal


def test_rec_not_in_census_refused():
    assert "is not named in run" in _read(Fake(*_docs()), rec="rec-9").refusal


def test_tampered_record_dropped_by_rejoin():
    assert "no clean verdict record" in _read(Fake(*_docs(sha="tampered"))).refusal


def test_followed_redirect_body_is_read():
    fake = Fake(*_docs())
    fake.archive_status = 200
    assert _read(fake).refusal is None
    fake.archive_status = 302
    assert "answered 302" in _read(fake).refusal


def test_missing_token_refused(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert trv.read_run_verdict("rec-1", RUN, repo=REPO).refusal == "no GitHub token"


def test_artifact_names_come_from_evidence_contract():
    rows = yaml.safe_load((ROOT / "docs/contracts/github-actions-evidence.yaml").read_text(encoding="utf-8"))[
        "artifact_uploads"
    ]
    want = {
        r["job"]: r["artifact"].replace("${{ github.run_id }}", str(RUN))
        for r in rows
        if r["workflow"] == ".github/workflows/ci.yml"
    }
    assert trv._artifact_names(RUN) == {j: want[j] for j in trv._JOBS}
    fake = Fake(*_docs())
    _read(fake)
    assert len([u for u in fake.urls if u.endswith("/zip")]) == 2


def test_non_covering_run_refuses_junit_rec(capsys):
    census, verdict = _docs(covers=False, route=ROUTE_JUNIT)
    got = _read(Fake(census, verdict))
    assert "does not bind rec-1's junit verdict (covers=False)" in got.refusal
    census["entries"][0]["route"] = ROUTE_STATIC
    assert _read(Fake(census, verdict)).record is not None


def test_closing_sha_comes_from_census():
    census, verdict = _docs()
    census["entries"][0]["closing_sha"] = "c" * 40
    got = _read(Fake(census, verdict))
    assert got.closing_sha == "c" * 40 and got.head_sha == HEAD


def test_cli_stdout_is_one_json_object(monkeypatch, capsys, tmp_path):
    census, verdict = _docs(covers=False, route=ROUTE_JUNIT)
    summary = tmp_path / "summary.md"
    summary.write_text("")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    fake = Fake(census, verdict)
    monkeypatch.setattr(trv, "UrllibTransport", lambda token: fake)
    monkeypatch.setattr(trv.github_repository, "full_name", lambda: REPO)
    assert trv.main(["--rec", "rec-1", "--run", str(RUN)]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["refusal"] and "rec-1 left OPEN" in err
    assert summary.read_text() == ""


def test_failed_github_read_refused():
    fake = Fake(*_docs())
    fake.status = 500
    assert "GitHub read failed" in _read(fake).refusal
    over = Fake(*_docs())
    over.archives[1] = b"x" * (trv.BODY_CAP + 1)
    assert "GitHub read failed" in _read(over).refusal
    listy = Fake(*_docs())
    listy.archives[1] = _zip([1, 2])
    assert "not a JSON object" in _read(listy).refusal


def test_module_never_writes():
    source = (ROOT / "scripts/ops_portal/trailer_run_verdict.py").read_text(encoding="utf-8")
    assert "ops_data_portal" not in source and "update_rec" not in source and "file_rec" not in source
    assert not re.search(r"import .*writer|ducklake_writer", source)


@pytest.mark.parametrize("bad", [b"not a zip"])
def test_bad_archive_is_a_refusal(bad):
    fake = Fake(*_docs())
    fake.archives[2] = bad
    assert "GitHub read failed" in _read(fake).refusal


def test_refusals_on_member_count_member_size_default_branch_and_listing():
    fake = Fake(*_docs())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.json", "{}")
        zf.writestr("b.json", "{}")
    fake.archives[1] = buf.getvalue()
    assert "expected 1" in _read(fake).refusal
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.json", " " * (trv.BODY_CAP + 10))
    over = Fake(*_docs())
    over.archives[1] = big.getvalue()
    assert "size cap" in _read(over).refusal
    nobranch = Fake(*_docs())
    nobranch.get_json = lambda url: (200, {} if url.endswith(REPO) else nobranch.run)
    assert "cannot read" in _read(nobranch).refusal
    nolist = Fake(*_docs())
    real = nolist.get_json
    nolist.get_json = lambda url: (404, None) if "/artifacts?" in url else real(url)
    assert "artifact list answered 404" in _read(nolist).refusal


class _Resp:
    def __init__(self, status: int, body: bytes) -> None:
        self.status, self._body = status, body

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._body[:n] if n >= 0 else self._body


def _http_error(code: int, location: str | None = None) -> urllib.error.HTTPError:
    headers = email.message.Message()
    if location:
        headers["Location"] = location
    return urllib.error.HTTPError("u", code, "m", headers, None)


def test_urllib_transport_json_archive_and_redirect_hops(monkeypatch):
    t = trv.UrllibTransport("tok")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: _Resp(200, b'{"a": 1}'))
    assert t.get_json("https://x") == (200, {"a": 1})

    def boom(req, timeout):
        raise _http_error(404)

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert t.get_json("https://x") == (404, None)

    seen: list[dict[str, str]] = []

    class Opener:
        def __init__(self, outcome):
            self.outcome = outcome

        def open(self, req, timeout):
            seen.append(dict(req.header_items()))
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    def hop(req, timeout):
        seen.append(dict(req.header_items()))
        return _Resp(200, b"zip")

    monkeypatch.setattr(urllib.request, "urlopen", hop)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_h: Opener(_http_error(302, "https://signed/x")))
    assert t.get_archive("https://api/zip") == (200, b"zip")
    assert "Authorization" in seen[0] and "Authorization" not in seen[1]
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_h: Opener(_Resp(200, b"direct")))
    assert t.get_archive("https://api/zip") == (200, b"direct")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_h: Opener(_http_error(302, None)))
    assert t.get_archive("https://api/zip") == (302, b"")
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_h: Opener(_http_error(302, "https://signed/x")))
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert t.get_archive("https://api/zip") == (404, b"")
    assert trv._NoRedirect().redirect_request() is None


def test_without_a_repository_name_the_read_is_refused(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    transport = Fake(*_docs())
    with use_project(make_fixture_project(tmp_path)):
        got = trv.read_run_verdict("rec-1", RUN, transport=transport)
    assert "ports.change_surface.github.repository" in got.refusal
