"""The persona-verdict-gate rule, its prepare-step inputs and its post wiring (rec-6356)."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.personas import app_token, gate_check, github_client, override, post_verdict, resolve_pr, route
from scripts.session import merge_checks
from tests.personas import posting

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 40
OTHER_SHA = "b" * 40
APP = 5817535
CODE, SCOUT, CRITIC = "code_reviewer", "decision_scout", "plan_critic"


def _cfg(sources: dict[str, str] | None = None, app: Any = APP, dup_app: bool = False) -> str:
    sources = dict.fromkeys(merge_checks.PERSONA_CLASSES, "in_session") | (sources or {})
    rows: list[dict[str, Any]] = [
        {"id": f"gates.{p}.verdict_source", "defaults": {"local": v, "cloud": v}} for p, v in sources.items()
    ]
    rows.append({"id": merge_checks.VERDICT_APP_ROW, "defaults": {"local": app, "cloud": app}})
    if dup_app:
        rows.append(rows[-1])
    return yaml.safe_dump({"settings": rows})


ACT = _cfg({CODE: "in_session", SCOUT: "in_session", CRITIC: "actions"})
ALL_ACT = _cfg(dict.fromkeys(merge_checks.PERSONA_CLASSES, "actions"))


def _run(persona: str, conclusion: str | None = "success", started: str | None = "2026-01-01T00:00:00Z", **kw: Any) -> dict:
    run: dict[str, Any] = {
        "name": merge_checks.persona_check_name(persona),
        "app": {"id": kw.get("app", APP)},
        "head_sha": kw.get("sha", SHA),
        "status": "completed" if conclusion else "queued",
        "conclusion": conclusion,
        "id": kw.get("id", 1),
    }
    if started:
        run["started_at"] = started
    return run


def _gate(*ids: str, refusal: str | None = None) -> dict[str, Any]:
    return {"applicable": list(ids), "refusal": refusal}


@pytest.mark.parametrize(
    ("runs", "complete", "app", "expected"),
    [
        ([_run(CRITIC)], True, APP, "success"),
        ([_run(CRITIC, "failure")], True, APP, "failure"),
        (
            [_run(CRITIC, "failure", "2026-01-01T00:00:00Z", id=1), _run(CRITIC, "success", "2026-01-02T00:00:00Z", id=2)],
            True,
            APP,
            "success",
        ),
        (
            [_run(CRITIC, "success", "2026-01-01T00:00:00Z", id=1), _run(CRITIC, "failure", "2026-01-02T00:00:00Z", id=2)],
            True,
            APP,
            "failure",
        ),
        ([], True, APP, None),
        ([_run(CRITIC, None)], True, APP, None),
        ([_run(CRITIC, "failure", id=1), _run(CRITIC, None, None, id=2)], True, APP, None),
        ([_run(CRITIC, app=15368)], True, APP, None),
        ([_run(CRITIC, sha=OTHER_SHA)], True, APP, None),
        ([_run(CRITIC)], False, APP, None),
        ([_run(CRITIC)], True, None, None),
        ([_run(CRITIC)], True, True, None),
        ([_run(CRITIC)], True, 0, None),
    ],
)
def test_gate_concludes_from_applicable_actions_checks_on_the_exact_head(
    runs: list[dict], complete: bool, app: Any, expected: str | None
) -> None:
    out = gate_check.conclude(_gate(CRITIC), runs, complete, SHA, app)
    assert (out[0] if out else None) == expected
    if out:
        assert gate_check.parse(out[2]) == _gate(CRITIC)


def test_gate_concludes_for_nothing_applicable_and_a_refusal() -> None:
    ok = gate_check.conclude(_gate(), [], False, SHA, None)
    assert ok is not None and ok[0] == "success" and gate_check.parse(ok[2]) == _gate()
    refused = gate_check.conclude(_gate(CRITIC, refusal="why\nnot"), [], False, SHA, None)
    assert refused is not None and refused[0] == "failure" and gate_check.parse(refused[2])["refusal"] == "why not"
    two = gate_check.conclude(_gate(CODE, CRITIC), [_run(CODE), _run(CRITIC, "failure")], True, SHA, APP)
    assert two is not None and CRITIC in two[2].splitlines()[0] and CODE not in two[2].splitlines()[0]


def test_gate_inputs_refuse_switch_backs_app_changes_and_unreadable_config() -> None:
    routes = [CRITIC]
    changed = {gate_check.CONFIG}
    assert gate_check.inputs(ACT, None, {"x"}, routes) == _gate(CRITIC)
    assert gate_check.inputs(None, ACT, {"x"}, routes)["refusal"]
    assert gate_check.inputs("a: [", ACT, {"x"}, routes)["refusal"].startswith("the configuration does not parse")
    assert gate_check.inputs(_cfg(dup_app=True), None, {"x"}, routes)["refusal"].endswith("more than once")
    assert gate_check.inputs(ACT, None, changed, routes)["refusal"] == "the head configuration is unreadable"
    assert gate_check.inputs(ACT, None, None, routes)["refusal"] == "the head configuration is unreadable"
    assert gate_check.inputs(ACT, "a: [", changed, routes)["refusal"].startswith("the configuration does not parse")
    assert gate_check.inputs(ACT, _cfg(dup_app=True), changed, routes)["refusal"].endswith("more than once")
    back = _cfg(dict.fromkeys(merge_checks.PERSONA_CLASSES, "in_session"))
    assert CRITIC in gate_check.inputs(ACT, back, changed, routes)["refusal"]
    assert "App id" in gate_check.inputs(ACT, ACT.replace(str(APP), "7"), changed, routes)["refusal"]
    removed = yaml.safe_dump({"settings": []})
    assert gate_check.inputs(ACT, removed, changed, routes)["refusal"]
    assert gate_check.inputs(ACT, ACT, changed, routes) == _gate(CRITIC)
    assert gate_check.inputs(ACT, ACT, changed, 5)["refusal"] == "the gate inputs failed: TypeError"  # type: ignore[arg-type]


def test_gate_applicable_is_base_actions_rows_intersect_unfiltered_routes() -> None:
    both = [CODE, CRITIC, SCOUT]
    assert gate_check.inputs(ALL_ACT, None, {"x"}, both) == _gate(CODE, SCOUT, CRITIC) | {"applicable": sorted(both)}
    assert gate_check.inputs(ACT, None, {"x"}, both)["applicable"] == [CRITIC]
    assert gate_check.inputs(ACT, None, {"x"}, [CODE])["applicable"] == []
    assert gate_check.inputs(ACT, ACT, {gate_check.CONFIG}, [CRITIC])["applicable"] == [CRITIC]


def test_gate_line_round_trips_and_pins_the_app_run() -> None:
    assert gate_check.line(_gate(CODE, CRITIC)) == f"persona-gate applicable={CODE},{CRITIC} refusal=none"
    assert gate_check.line(_gate()) == "persona-gate applicable=none refusal=none"
    refused = _gate(refusal="two words\nmore")
    assert gate_check.line(refused) == "persona-gate applicable=none refusal=two words more"
    assert gate_check.parse("text\n" + gate_check.line(refused) + "\n") == _gate(refusal="two words more")
    assert gate_check.parse(gate_check.line(_gate(CODE, CRITIC))) == _gate(CODE, CRITIC)
    assert gate_check.parse("no line") is None and gate_check.parse(None) is None
    runs = [_run(CRITIC, "success", id=1), _run(CRITIC, "failure", "2026-02-01T00:00:00Z", app=15368, id=2)]
    assert gate_check.conclude(_gate(CRITIC), runs, True, SHA, APP)[0] == "success"  # type: ignore[index]
    runs = [_run(CRITIC, "success", id=1), _run(CRITIC, "failure", "2026-02-01T00:00:00Z", sha=OTHER_SHA, id=2)]
    assert gate_check.conclude(_gate(CRITIC), runs, True, SHA, APP)[0] == "success"  # type: ignore[index]


def test_head_runs_pages_and_reports_short_or_failed_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {1: {"total_count": 3, "check_runs": [{"id": 1}, {"id": 2}]}, 2: {"total_count": 3, "check_runs": [{"id": 3}]}}
    monkeypatch.setattr(github_client, "get_json", lambda path, token: pages[int(path.rsplit("page=", 1)[1])])
    runs, complete = gate_check.head_runs("o/r", "t", SHA)
    assert complete and [r["id"] for r in runs] == [1, 2, 3]
    pages[2] = {"total_count": 3, "check_runs": []}
    assert gate_check.head_runs("o/r", "t", SHA)[1] is False
    pages[2] = {"total_count": "x", "check_runs": [{"id": 3}]}
    assert gate_check.head_runs("o/r", "t", SHA)[1] is False
    pages[2] = [1]  # type: ignore[assignment]
    assert gate_check.head_runs("o/r", "t", SHA)[1] is False

    def boom(path: str, token: str | None) -> Any:
        raise RuntimeError("500")

    monkeypatch.setattr(github_client, "get_json", boom)
    assert gate_check.head_runs("o/r", "t", SHA) == ([], False)


def _facts(*routes: str, changed: Any = (), refusal: str | None = None) -> dict[str, Any]:
    """What the routing step hands the gate's step."""
    return {"refusal": refusal} if refusal else {"routes": list(routes), "changed": None if changed is None else list(changed)}


def _work(tmp_path: Path, gate: Any = None, head: str | None = SHA, raw: str | None = None) -> Path:
    work = tmp_path / "work"
    (work / "prepared").mkdir(parents=True)
    if head is not None:
        (work / "prepared" / "resolution.json").write_text(json.dumps({"resolved": True, "head_sha": head}))
    if raw is not None:
        (work / "prepared" / gate_check.GATE_FILE).write_text(raw)
    elif gate is not None:
        (work / "prepared" / gate_check.GATE_FILE).write_text(json.dumps(gate))
    return work


def _body(persona: str, conclusion: str) -> dict[str, Any]:
    return {
        "name": merge_checks.persona_check_name(persona),
        "head_sha": SHA,
        "conclusion": conclusion,
        "title": "t",
        "summary": "s",
        "text": None,
    }


def test_planned_gate_body_and_its_none_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    reads: list[str] = []
    state: dict[str, Any] = {"runs": []}

    def get_json(path: str, token: str | None) -> Any:
        reads.append(path)
        return {"total_count": len(state["runs"]), "check_runs": state["runs"]}

    monkeypatch.setattr(github_client, "get_json", get_json)
    plan = lambda w, bodies=(): gate_check.planned(w, "o/r", "t", list(bodies))  # noqa: E731
    assert plan(_work(tmp_path / "a")) is None
    assert plan(_work(tmp_path / "b", raw="not json")) is None
    assert plan(_work(tmp_path / "c", gate=_facts(), head="")) is None
    assert plan(_work(tmp_path / "d", gate=_facts(), head=None)) is None
    out = plan(_work(tmp_path / "e", gate=_facts()))
    assert out is not None and out["name"] == gate_check.CHECK_NAME and out["conclusion"] == "success" and not reads
    out = plan(_work(tmp_path / "f", gate=_facts(CRITIC, refusal="no")))
    assert out is not None and out["conclusion"] == "failure" and not reads
    work = _work(tmp_path / "g", gate=_facts(CRITIC))
    assert plan(work) is None and reads
    assert plan(work, [_body(CRITIC, "success")])["conclusion"] == "success"  # type: ignore[index]
    assert plan(work, [_body(CRITIC, "failure")])["conclusion"] == "failure"  # type: ignore[index]
    state["runs"] = [_run(CRITIC, "failure")]
    assert plan(work, [_body(CRITIC, "success")])["conclusion"] == "success"  # type: ignore[index]
    state["runs"] = [_run(CRITIC, None, None)]
    assert plan(work, [_body(CRITIC, "success")]) is None

    monkeypatch.setattr(gate_check, "_main_text", lambda: _cfg(app=None))
    assert plan(work, [_body(CRITIC, "success")]) is None
    assert plan(_work(tmp_path / "h", gate=_facts())) is None
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)

    def broken(path: str, token: str | None) -> Any:
        raise ValueError("x")

    monkeypatch.setattr(github_client, "get_json", broken)
    assert plan(work, [_body(CRITIC, "success")]) is None


def _wire(monkeypatch: pytest.MonkeyPatch, runs: list[dict[str, Any]] | Exception) -> list[tuple[str, str]]:
    log: list[tuple[str, str]] = []

    @contextlib.contextmanager
    def session(repo: str, app: int) -> Iterator[str]:
        log.append(("mint", ""))
        yield "app-token"

    def get_json(path: str, token: str | None) -> Any:
        log.append(("read", path))
        if isinstance(runs, Exception):
            raise runs
        return {"total_count": len(runs), "check_runs": runs}

    def request(method: str, url: str, token: str | None, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        log.append(("post", body["name"]))
        return 201, json.dumps({"app": {"id": APP}}).encode()

    monkeypatch.setattr(app_token, "session", session)
    monkeypatch.setattr(github_client, "get_json", get_json)
    monkeypatch.setattr(resolve_pr, "request", request)
    monkeypatch.setattr(override, "app_id", lambda: APP)
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    return log


def test_post_all_posts_the_gate_last_with_every_read_before_the_mint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    persona = merge_checks.persona_check_name(CRITIC)
    log = _wire(monkeypatch, [_run(CRITIC, "failure")])
    monkeypatch.setattr(post_verdict, "plan_all", lambda *a: [_body(CRITIC, "success")])
    work = _work(tmp_path / "a", gate=_facts(CRITIC))
    assert posting.post_all(ROOT, work, "o/r", "t") == [persona, gate_check.CHECK_NAME]
    kinds = [k for k, _ in log]
    assert kinds.index("mint") > max(i for i, k in enumerate(kinds) if k == "read")
    assert kinds.count("mint") == 1 and log[-1] == ("post", gate_check.CHECK_NAME)

    _wire(monkeypatch, [])
    monkeypatch.setattr(post_verdict, "plan_all", lambda *a: [])
    assert posting.post_all(ROOT, _work(tmp_path / "b", gate=_facts()), "o/r", "t") == [gate_check.CHECK_NAME]

    _wire(monkeypatch, RuntimeError("500"))
    monkeypatch.setattr(post_verdict, "plan_all", lambda *a: [_body(CRITIC, "success")])
    assert posting.post_all(ROOT, _work(tmp_path / "c", gate=_facts(CRITIC)), "o/r", "t") == [persona]

    _wire(monkeypatch, [_run(CRITIC, None, None)])
    assert posting.post_all(ROOT, _work(tmp_path / "d", gate=_facts(CRITIC)), "o/r", "t") == [persona]

    _wire(monkeypatch, [])
    assert posting.post_all(ROOT, _work(tmp_path / "e"), "o/r", "t") == [persona]
    monkeypatch.setattr(post_verdict, "plan_all", lambda *a: [])
    assert posting.post_all(ROOT, _work(tmp_path / "f"), "o/r", "t") == []

    def refused() -> int:
        raise override.Refused("none")

    monkeypatch.setattr(override, "app_id", refused)
    monkeypatch.setattr(gate_check, "_main_text", lambda: _cfg(app=None))
    monkeypatch.setattr(post_verdict, "plan_all", lambda *a: [])
    assert posting.post_all(ROOT, _work(tmp_path / "g", gate=_facts()), "o/r", "t") == []
    assert posting.post_all(ROOT, _work(tmp_path / "h", gate=_facts(refusal="r")), "o/r", "t") == []


def _main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resolution: dict[str, Any], files: Any, config: str | None = ALL_ACT
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    ws = tmp_path / "ws" / "main"
    (ws / "docs/contracts").mkdir(parents=True)
    (ws / "ontheloop/agents").mkdir(parents=True)
    for rel in route.persona_index.rels():
        (ws / rel).write_text((ROOT / rel).read_text(encoding="utf-8"))
    if config is not None:
        (ws / route.CONFIG).write_text(config)
    monkeypatch.setenv("OTL_PROJECT_ROOT", str(ROOT))  # run.py main() pins it before it calls the verb
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": {"path": route.TRIGGER_PATH, "conclusion": "success"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    if isinstance(files, Exception):

        def changed(*a: Any) -> Any:
            raise files

        monkeypatch.setattr(route, "changed_files", changed)
    else:
        monkeypatch.setattr(route, "changed_files", lambda *a: files)
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(resolution))
    assert route.main([]) == 0
    return tmp_path / "prepared"


CODE_FILES = ([{"filename": "scripts/x.py", "status": "modified"}], False, "m")
NORMAL = {"resolved": True, "head_sha": SHA, "base_ref": "main", "draft": False}
OVERRIDE = {**NORMAL, "override": {"run_id": 1}}


def test_route_main_writes_gate_inputs_on_both_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prepared = _main(tmp_path / "n", monkeypatch, NORMAL, CODE_FILES)
    assert json.loads((prepared / "gate.json").read_text()) == _facts(CODE, changed=["scripts/x.py"])
    assert set(json.loads((prepared / "routes.json").read_text())) == {
        "routes",
        "plan_paths",
        "fixture_paths",
        "carried",
        "rescout",
        "rescout_blocked",
    }
    prepared = _main(tmp_path / "o", monkeypatch, OVERRIDE, CODE_FILES)
    assert json.loads((prepared / "gate.json").read_text()) == _facts(CODE, changed=["scripts/x.py"])
    assert json.loads((prepared / "routes.json").read_text())["routes"] == []
    assert not (_main(tmp_path / "u", monkeypatch, {"resolved": False}, CODE_FILES) / "gate.json").exists()


def test_route_main_gate_refuses_instead_of_raising_on_the_override_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = _main(tmp_path / "a", monkeypatch, OVERRIDE, RuntimeError("compare"))
    assert "unreadable" in json.loads((prepared / "gate.json").read_text())["refusal"]
    prepared = _main(tmp_path / "b", monkeypatch, {"resolved": True, "override": {"run_id": 1}}, CODE_FILES)
    assert json.loads((prepared / "gate.json").read_text())["refusal"] == "the override resolution has no base or head"


def test_route_main_gate_reads_the_head_config_and_refuses_an_unreadable_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state: dict[str, Any] = {"base": ACT, "head": ALL_ACT}
    monkeypatch.setattr(gate_check, "_main_text", lambda: state["base"])
    monkeypatch.setattr(github_client, "raw_text", lambda *a: state["head"])

    def judged(name: str, resolution: dict[str, Any], files: Any) -> str | None:
        prepared = _main(tmp_path / name, monkeypatch, resolution, files)
        return gate_check.judged(json.loads((prepared / "gate.json").read_text()), "o/r", "t", SHA)["refusal"]

    touching = ([{"filename": route.CONFIG, "status": "modified"}], False, "m")
    assert judged("a", OVERRIDE, touching) is None
    state["head"] = None
    assert judged("b", NORMAL, touching) == "the head configuration is unreadable"
    assert judged("c", NORMAL, ([], True, "m")) == "the head configuration is unreadable"
    assert judged("d", NORMAL, CODE_FILES) is None
    state["base"] = None
    assert judged("e", NORMAL, CODE_FILES) == "the base configuration is unreadable"


@pytest.mark.parametrize(
    "facts", [{}, {"routes": "x", "changed": []}, {"routes": [], "changed": "x"}, {"routes": []} | {"changed": 5}]
)
def test_malformed_routing_facts_are_refused(facts: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    assert gate_check.judged(facts, "o/r", "t", SHA) == _gate(refusal="the routing facts are malformed")


def test_a_document_that_already_holds_the_gate_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(_work(tmp_path, gate=_facts()))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    held = json.dumps({"app_id": APP, "bodies": [_body(CRITIC, "success") | {"name": gate_check.CHECK_NAME}]})
    Path("to-post.json").write_text(held)
    assert gate_check.main([]) == 1 and Path("to-post.json").read_text() == held
    assert "PERSONA-VERDICT FAIL ValueError" in capsys.readouterr().out


@pytest.mark.parametrize("status", [403, 404, 429, 502, None])
def test_the_gate_verb_fails_when_the_head_configuration_read_fails(
    status: int | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(*args: Any) -> tuple[int, bytes]:
        if status is None:
            raise OSError("no network")
        return status, b""

    monkeypatch.chdir(_work(tmp_path, gate=_facts(CODE, changed=None)))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(github_client, "_answer", answer)
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    held = json.dumps({"app_id": APP, "bodies": [_body(CRITIC, "success")]})
    Path("to-post.json").write_text(held)
    code, said = gate_check.main([]), capsys.readouterr().out
    if status == 404:
        assert code == 0 and "PERSONA-VERDICT gate=failure" in said, said
    else:
        assert code == 1 and "PERSONA-VERDICT FAIL RuntimeError" in said, said
        assert Path("to-post.json").read_text() == held


def _rows(state: dict[str, str]) -> str:
    """ACT with an advisory_runs row per named persona."""
    data = yaml.safe_load(ACT)
    data["settings"] += [{"id": f"gates.{p}.advisory_runs", "defaults": {"local": v, "cloud": v}} for p, v in state.items()]
    return yaml.safe_dump(data)


def test_gate_waits_for_awaited_advisory_personas_before_concluding() -> None:
    routes = [CODE, CRITIC]
    gate = gate_check.inputs(ACT, None, {"x"}, routes)
    assert gate == {"applicable": [CRITIC], "awaited": [CODE], "refusal": None}
    done = _run(CRITIC)
    for waiting in ([], [_run(CODE, None)], [_run(CODE, sha=OTHER_SHA)], [_run(CODE, app=15368)]):
        assert gate_check.conclude(gate, [done, *waiting], True, SHA, APP) is None
    queued = {**_run(CODE, None), "status": "in_progress"}
    assert gate_check.conclude(gate, [done, queued], True, SHA, APP) is None

    only = gate_check.inputs(ACT, None, {"x"}, [CODE])
    assert only == {"applicable": [], "awaited": [CODE], "refusal": None}
    assert gate_check.conclude(only, [], True, SHA, APP) is None
    for conclusion in ("success", "failure", "cancelled"):
        out = gate_check.conclude(only, [_run(CODE, conclusion)], True, SHA, APP)
        assert out is not None and out[0] == "success" and conclusion not in out[2].replace("succeeded", "")

    failed = gate_check.conclude(gate, [_run(CRITIC, "failure"), _run(CODE, "failure")], True, SHA, APP)
    assert failed is not None and failed[0] == "failure" and CODE not in failed[2].splitlines()[0]

    assert gate_check.inputs(_rows({CODE: "disabled"}), None, {"x"}, routes) == _gate(CRITIC)
    assert gate_check.inputs(ALL_ACT, None, {"x"}, routes).get("awaited") is None
    bad = gate_check.inputs(_rows({CODE: "off"}), None, {"x"}, routes)
    assert "advisory_runs" in bad["refusal"] and "operator merge" in bad["refusal"]
    refused = gate_check.conclude(bad, [], True, SHA, APP)
    assert refused is not None and refused[0] == "failure"


def test_a_change_turning_advisory_runs_off_refuses() -> None:
    changed = {gate_check.CONFIG}
    enabled, disabled = _rows({CODE: "enabled"}), _rows({CODE: "disabled"})
    for base, head in (
        (enabled, disabled),
        (ACT, disabled),
        (enabled, _rows({CODE: "off"})),
        (disabled, _rows({CODE: "off"})),
    ):
        refusal = gate_check.inputs(base, head, changed, [CODE])["refusal"]
        assert refusal and "advisory_runs off" in refusal and CODE in refusal
    for base, head in ((disabled, enabled), (disabled, ACT), (enabled, enabled), (disabled, disabled)):
        assert gate_check.inputs(base, head, changed, [CODE])["refusal"] is None


def test_gate_line_parse_round_trips_awaited_and_reads_old_summaries() -> None:
    gate = {"applicable": [CRITIC], "awaited": [CODE, SCOUT], "refusal": None}
    text = gate_check.line(gate)
    assert text == f"persona-gate applicable={CRITIC} awaited={CODE},{SCOUT} refusal=none"
    assert gate_check.parse("words\n" + text) == gate
    old = f"persona-gate applicable={CRITIC} refusal=none"
    assert gate_check.parse(old) == _gate(CRITIC)


def test_planned_overlays_its_own_awaited_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    monkeypatch.setattr(github_client, "get_json", lambda path, token: {"total_count": 0, "check_runs": []})
    work = _work(tmp_path, gate=_facts(CODE))
    assert gate_check.planned(work, "o/r", "t", []) is None
    out = gate_check.planned(work, "o/r", "t", [_body(CODE, "failure")])
    assert out is not None and out["conclusion"] == "success"


def _judged(ident: int, title: str, conclusion: str | None, **kw: Any) -> dict:
    run = _run(kw.pop("persona", CRITIC), conclusion, f"2026-01-0{ident}T00:00:00Z", id=ident, **kw)
    return run | {"output": {"title": title}}


def _revise(ident: int, **kw: Any) -> dict:
    return _judged(ident, "verdict REVISE", "failure", **kw)


def _proceed(ident: int, **kw: Any) -> dict:
    return _judged(ident, "verdict PROCEED", "success", **kw)


def _no_result(ident: int) -> dict:
    return _judged(ident, "no result", "failure")


def _overridden(ident: int) -> dict:
    return _judged(ident, "REVISE overridden by op", "success")


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([_revise(1), _proceed(2)], "failure"),
        ([_revise(1), _no_result(2), _proceed(3)], "failure"),
        ([_proceed(1), _revise(2), _proceed(3)], "failure"),
        ([_no_result(1), _proceed(2)], "success"),
        ([_revise(1), _overridden(2)], "success"),
        ([_revise(1), _proceed(2), _overridden(3)], "success"),
        ([_overridden(1), _revise(2)], "failure"),
        ([_revise(1, sha=OTHER_SHA), _proceed(2)], "success"),
        ([_revise(1, app=15368), _proceed(2)], "success"),
    ],
)
def test_a_later_proceed_on_the_same_head_does_not_clear_a_revise(runs: list[dict], expected: str) -> None:
    out = gate_check.conclude(_gate(CRITIC), runs, True, SHA, APP)
    assert out is not None and out[0] == expected
    held = expected == "failure" and runs[-1]["conclusion"] == "success"
    assert ("a later run does not clear it" in out[2]) == held
    assert gate_check.parse(out[2]) == _gate(CRITIC)


def test_a_running_repeat_after_a_revise_still_holds_the_gate_open() -> None:
    running = _judged(3, "", None)
    assert gate_check.conclude(_gate(CRITIC), [_revise(1), running], True, SHA, APP) is None
    assert gate_check.conclude(_gate(CRITIC), [_revise(1), _proceed(2), running], True, SHA, APP) is None
    gate = {"applicable": [CRITIC], "awaited": [CODE], "refusal": None}
    waiting = [_proceed(1), _revise(2, persona=CODE), _judged(3, "", None, persona=CODE)]
    assert gate_check.conclude(gate, waiting, True, SHA, APP) is None
    done = [_proceed(1), _revise(2, persona=CODE), _proceed(3, persona=CODE)]
    out = gate_check.conclude(gate, done, True, SHA, APP)
    assert out is not None and out[0] == "success"


def test_planned_keeps_an_earlier_revise_over_its_own_proceed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate_check, "_main_text", lambda: ACT)
    listed = {"total_count": 1, "check_runs": [_revise(1)]}
    monkeypatch.setattr(github_client, "get_json", lambda path, token: listed)
    own = _body(CRITIC, "success") | {"title": "verdict PROCEED"}
    out = gate_check.planned(_work(tmp_path, gate=_facts(CRITIC)), "o/r", "t", [own])
    assert out is not None and out["conclusion"] == "failure"
    released = own | {"title": "REVISE overridden by op"}
    out = gate_check.planned(_work(tmp_path / "override", gate=_facts(CRITIC)), "o/r", "t", [released])
    assert out is not None and out["conclusion"] == "success"
