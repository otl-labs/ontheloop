"""The Terraform plan reviewer's route: only the trusted plan run starts it, and only its own matching digest is read."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import urllib.error
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import (
    app_token,
    gate_check,
    keyed_run,
    override,
    post_verdict,
    resolve_pr,
    route,
    transcript_stage,
    verdict_inputs,
)
from scripts.personas.terraform_review import builder, handover
from src.persona_hosts import image_pin
from src.telemetry import staging
from tests.personas import posting

ROOT = Path(__file__).resolve().parents[2]
REPO, HEAD, BASE = "o/r", "a" * 40, "b" * 40
PERSONA = builder.PERSONA
DIGEST = b"Plan summary: 1 to change\n"
TF = "terraform/personal/queue.tf"
PLAN = "docs/plans/PLAN-queue.yaml"
STARTED = "2026-12-24T10:00:00Z"
RUN = {"id": 5, "event": "pull_request_target", "path": builder.UPSTREAM, "run_started_at": STARTED}
RESOLUTION = {"resolved": True, "allowlisted": True, "number": 7, "head_sha": HEAD, "base_ref": "main", "draft": False}
BINDING = {"pr": 7, "head_sha": HEAD, "plan_sha256": "c" * 64, "digest_sha256": hashlib.sha256(DIGEST).hexdigest()}
APP_ID = 424242
GOLDEN = ROOT / "tests/fixtures/turn_capture/golden/litellm/tool_round_with_repair.json"


def _artifact(number: int = 1, created: str = "2026-12-24T10:05:00Z", **over: Any) -> dict[str, Any]:
    return {"id": number, "name": handover.ARTIFACT, "expired": False, "created_at": created, **over}


def _zip(binding: Any = BINDING, digest: bytes = DIGEST, **extra: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in {"digest.txt": digest, "binding.json": json.dumps(binding).encode(), **extra}.items():
            zf.writestr(name, data)
    return out.getvalue()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """GitHub's side of one trusted plan run, editable by each test; answers are what the live API gives."""
    state: dict[str, Any] = {
        "artifacts": [_artifact()],
        "zip": _zip(),
        "files": [{"filename": TF, "status": "modified"}, {"filename": PLAN, "status": "modified"}],
        "unknown": False,
        "texts": {(TF, BASE): "before", (TF, HEAD): "after"},
        "asked": [],
    }

    def request(method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        state["asked"].append(url)
        if url.endswith("/actions/runs/5/artifacts?per_page=100"):
            return 200, json.dumps({"artifacts": state["artifacts"]}).encode()
        path, ref = url.split("/contents/")[1].split("?ref=")
        text = state["texts"].get((path, ref))
        return (404, b"") if text is None else (200, text.encode()) if isinstance(text, str) else (text, b"")

    monkeypatch.setattr(resolve_pr, "request", request)
    monkeypatch.setattr(handover, "_archive", lambda repo, number, token: state["zip"])
    monkeypatch.setattr(route, "changed_files", lambda *a: (state["files"], state["unknown"], BASE))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(RESOLUTION))
    (tmp_path / "event.json").write_text(json.dumps({"workflow_run": RUN}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(tmp_path / "event.json"))
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    return state


def _routes() -> dict[str, Any]:
    assert route.main([]) == 0
    return json.loads(Path("prepared/routes.json").read_text())


def test_trusted_plan_run_routes_the_reviewer_on_the_claude_role(world: dict[str, Any], tmp_path: Path) -> None:
    assert _routes() == {"routes": [PERSONA], "plan_paths": [PLAN], "trusted_plan": True, "binding": BINDING}
    assert json.loads(builder.PREPARED.read_text()) == {
        "digest": DIGEST.decode(),
        "files": [{"path": TF, "before": "before", "after": "after"}],
    }
    assert (tmp_path / "out").read_text() == "routes=1\nfixture=false\nfallback_drill=false\nkeyed=true\n"
    assert not Path("prepared", gate_check.GATE_FILE).exists()


@pytest.mark.parametrize(
    "rows",
    [[], [_artifact(name="other")], [_artifact(expired=True)]],
    ids=["none", "other-name", "expired"],
)
def test_a_run_that_handed_nothing_over_routes_nothing(world: dict[str, Any], tmp_path: Path, rows: list[Any]) -> None:
    world["artifacts"] = rows
    assert _routes() == {"routes": [], "plan_paths": [], "trusted_plan": True}
    assert not builder.PREPARED.exists() and "keyed=false" in (tmp_path / "out").read_text()


def test_an_earlier_attempts_hand_over_is_never_read(
    world: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[int] = []
    monkeypatch.setattr(handover, "_archive", lambda repo, number, token: read.append(number) or world["zip"])
    earlier = _artifact(number=9, created="2026-12-24T09:59:59Z")
    world["artifacts"] = [earlier]
    assert _routes()["routes"] == [] and read == []
    world["artifacts"] = [earlier, _artifact(number=8)]
    assert _routes()["routes"] == [PERSONA] and read == [8]


def test_a_trusted_plan_with_no_bound_reviewer_stops(
    world: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contract = tmp_path / "main" / route.PERSONAS_CONTRACT
    contract.parent.mkdir(parents=True)
    contract.write_text("apply_verdict_personas: []\npersonas: []\n")
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    with pytest.raises(RuntimeError, match="has no reviewer"):
        route.main([])
    with pytest.raises(RuntimeError, match="has no reviewer"):
        resolve_pr.resolve({"workflow_run": RUN}, REPO, "t")
    assert resolve_pr.resolve({"workflow_run": {**RUN, "event": "push"}}, REPO, "t")["resolved"] is False


REFUSED = {
    "other-pull-request": _zip({**BINDING, "pr": 8}),
    "other-head": _zip({**BINDING, "head_sha": BASE}),
    "changed-digest": _zip(digest=DIGEST + b"x"),
    "extra-key": _zip({**BINDING, "note": "x"}),
    "short-plan-hash": _zip({**BINDING, "plan_sha256": "c"}),
    "not-a-mapping": _zip([1]),
    "third-file": _zip(**{"plan.json": b"{}"}),
    "not-a-zip": b"no",
    "over-the-cap": b"0" * (handover.BODY_CAP + 1),
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_a_hand_over_that_does_not_match_this_head_fails_the_check(world: dict[str, Any], case: str) -> None:
    world["zip"] = REFUSED[case]
    assert _routes() == {"routes": [PERSONA], "plan_paths": [], "trusted_plan": True}
    assert not builder.PREPARED.exists()


def test_a_first_role_the_fallback_job_does_not_run_fails_the_check(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert keyed_run.JOB_ROLES["run-fallback"] == handover.JOB_ROLE
    monkeypatch.setattr(handover.tier_selection, "first_role", lambda persona, provider: "primary")
    assert _routes() == {"routes": [PERSONA], "plan_paths": [], "trusted_plan": True}
    assert not builder.PREPARED.exists()


def test_an_incomplete_file_list_or_an_unreadable_file_fails_the_check(world: dict[str, Any]) -> None:
    world["unknown"] = True
    assert "binding" not in _routes()
    world["unknown"] = False
    world["texts"][(TF, HEAD)] = 500
    doc = _routes()
    assert doc["routes"] == [PERSONA] and "binding" not in doc and not builder.PREPARED.exists()


def test_an_author_off_the_allowlist_gets_no_digest_read(world: dict[str, Any], tmp_path: Path) -> None:
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps({**RESOLUTION, "allowlisted": False}))
    assert "binding" not in _routes() and not builder.PREPARED.exists()


def test_the_code_read_is_the_planned_root_at_the_merge_base_and_the_head(world: dict[str, Any]) -> None:
    old = "terraform/personal/old.tf"
    world["texts"].update({(old, BASE): "moved", ("terraform/personal/new.tf", HEAD): "moved on", (old, HEAD): "x"})
    files = [
        {"filename": "terraform/personal/new.tf", "status": "renamed", "previous_filename": old},
        {"filename": TF, "status": "removed"},
        {"filename": "terraform/github/main.tf", "status": "modified"},
        {"filename": "terraform/personal/README.md", "status": "added"},
    ]
    assert handover.code_files(REPO, files, BASE, HEAD, "t") == [
        {"path": "terraform/personal/new.tf", "before": "moved", "after": "moved on"},
        {"path": TF, "before": "before", "after": None},
    ]
    world["texts"][(TF, HEAD)] = "new"
    (added,) = handover.code_files(REPO, [{"filename": TF, "status": "added"}], BASE, HEAD, "t")
    assert added["before"] is None and added["after"] == "new"


@pytest.mark.parametrize(
    ("over", "resolved"),
    [({}, True), ({"path": ".github/workflows/other.yml"}, False), ({"event": "push"}, False)],
    ids=["trusted-plan", "another-pull_request_target-workflow", "another-event"],
)
def test_only_the_trusted_plan_resolves_from_pull_request_target(
    monkeypatch: pytest.MonkeyPatch, over: dict[str, str], resolved: bool
) -> None:
    row = {"number": 7, "head": {"sha": HEAD, "repo": {"full_name": REPO}}, "base": {"ref": "main"}, "user": {"login": "d"}}

    def request(method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        return 200, json.dumps({"role_name": "admin"} if "/permission" in url else [row]).encode()

    monkeypatch.setattr(resolve_pr, "request", request)
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    run = {**RUN, "head_sha": HEAD, "head_repository": {"full_name": REPO}, "head_branch": "feat", **over}
    assert resolve_pr.resolve({"workflow_run": run}, REPO, "t")["resolved"] is resolved


class _Reply(io.BytesIO):
    status = 200


def test_the_download_follows_the_signed_address_without_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []

    class _Opener:
        def open(self, request: urllib.request.Request, timeout: int) -> Any:
            asked.append(request)
            raise urllib.error.HTTPError(request.full_url, state["code"], "", {"Location": state["to"]}, None)  # type: ignore[arg-type]

    def urlopen(url: str, timeout: int) -> _Reply:
        asked.append(url)
        return _Reply(b"zip")

    state: dict[str, Any] = {"code": 302, "to": "https://store.example/signed"}
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a: _Opener())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert handover._archive(REPO, 3, "t") == b"zip"
    assert (
        asked[0].full_url.endswith("/repos/o/r/actions/artifacts/3/zip") and asked[0].get_header("Authorization") == "Bearer t"
    )
    assert asked[1] == "https://store.example/signed"
    for state["code"], state["to"] in ((410, ""), (302, "http://store.example/plain")):
        with pytest.raises(handover.Refused):
            handover._archive(REPO, 3, "t")
    monkeypatch.setattr(_Opener, "open", lambda self, request, timeout: _Reply(b"zip"))
    with pytest.raises(handover.Refused, match="not a redirect"):
        handover._archive(REPO, 3, "t")
    assert handover._NoRedirect().redirect_request() is None


def test_its_run_is_captured_in_full(world: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    routed = _routes()["routes"]
    files = json.loads(GOLDEN.read_text(encoding="utf-8"))["files"]
    result = {"events": json.loads(files["events.json"]), "content": files["content.jsonl"], "content_status": "ok"}
    monkeypatch.setattr(keyed_run, "project_ref", lambda root: "ref")
    monkeypatch.setattr(keyed_run, "checked_out_sha", lambda root: "c" * 40)
    env = {
        "GITHUB_RUN_ID": "77",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_SHA": HEAD,
        "GITHUB_REF": "refs/heads/main",
    }
    puts: list[tuple[str, dict[str, Any]]] = []

    def put(env: Any, region: str, bucket: str, key: str, body: bytes, policy: str) -> str:
        puts.append((key, json.loads(body)))
        return staging.STAGED

    transcript_stage.stage({**env, "GITHUB_JOB": "run-fallback"}, tmp_path, ROOT, result, put)
    assert (tmp_path / "results" / f"transcript-{PERSONA}.status").read_text().strip() == staging.STAGED
    ((key, body),) = puts
    assert routed == [PERSONA] and key == staging.staging_key("77", 1, "run-fallback", PERSONA)
    (batch,) = body["batches"]
    rows = batch["rows"]
    assert batch["table"] == "telemetry_transcripts" and "You are the persona." in {row["content"] for row in rows}
    assert not any(row["content_truncated"] for row in rows)
    assert {row["session_ref"] for row in rows} == {"litellm:gha:77/1/run-fallback/1"}


def test_the_check_names_the_plan_code_and_purpose_it_judged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.contextmanager
    def session(repo: str, app: int) -> Iterator[str]:
        yield "app-token"

    monkeypatch.setattr(app_token, "session", session)
    monkeypatch.setattr(override, "app_id", lambda: APP_ID)
    monkeypatch.setattr(override, "lookup", lambda *a: None)
    for name in ("prepared", "results-fallback"):
        (tmp_path / name).mkdir()
    prepared = {"plan": "", "terraform_digest": "d", "terraform_change": "code", "plan_purpose": "why"}
    docs = {
        "prepared/resolution.json": RESOLUTION,
        "prepared/routes.json": {"routes": [PERSONA], "plan_paths": [], "trusted_plan": True, "binding": BINDING},
        f"prepared/input-{PERSONA}.json": prepared,
        f"results-fallback/{PERSONA}.json": {
            "route": PERSONA,
            "exit_code": 0,
            "timed_out": False,
            "stdout": json.dumps(
                {"outcome": "success", "verdict": "REVISE", "findings": [], "reason": "The queue | is open."}
            ),
            "run_ref": "litellm:gha:900/1/run-fallback/1/run-fallback",
            "image_digest": "sha256:" + "e" * 64,
        },
    }
    for name, doc in docs.items():
        (tmp_path / name).write_text(json.dumps(doc))
    monkeypatch.setattr(post_verdict.execute, "schema_for", lambda root, name, kind: {"type": "object"})
    monkeypatch.setattr(post_verdict.execute, "failure_schema_for", lambda root, name: {"type": "object"})
    bodies: list[Any] = []
    created = json.dumps({"id": 1, "app": {"id": APP_ID}}).encode()
    monkeypatch.setattr(resolve_pr, "request", lambda m, u, t, b=None, accept="": (bodies.append(b), (201, created))[1])
    posting.post_all(ROOT, tmp_path, REPO, "t")
    (body,) = [b for b in bodies if b and b.get("name") == f"persona-verdict/{PERSONA}"]
    assert body["conclusion"] == "failure" and body["output"]["title"] == "verdict REVISE"
    assert body["output"]["summary"].startswith("Verdict: REVISE. `The queue") and "is open.`" in body["output"]["summary"]
    (line,) = [ln for ln in body["output"]["text"].split("\n") if ln.startswith(verdict_inputs.BINDING_PREFIX)]
    assert line in body["output"]["text"].split("\n")[:2]
    record = json.loads(line.removeprefix(verdict_inputs.BINDING_PREFIX).removesuffix(" -->"))
    assert record == {
        **BINDING,
        "input_sha256": {
            "terraform_digest": hashlib.sha256(b"d").hexdigest(),
            "terraform_change": hashlib.sha256(b"code").hexdigest(),
            "plan_purpose": hashlib.sha256(b"why").hexdigest(),
        },
        "contract_version": 2,
        "image_digest": image_pin.load_pin(ROOT).digest,
    }
