"""Unit tests of the required-checks predicate (scripts.session.merge_checks), in process."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from scripts.personas import execute, post_verdict, route
from scripts.session import merge_checks as mc

REQ = ["pr-validate", "terraform-validate"]


def run(
    name: str,
    conclusion: str | None = "success",
    status: str = "completed",
    started: str | None = "2026-11-12T10:00:00Z",
    run_id: int = 1,
    app: str = "github-actions",
) -> dict[str, object]:
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": started,
        "id": run_id,
        "app": {"slug": app},
    }


def green() -> list[dict[str, object]]:
    return [run("pr-validate", run_id=1), run("terraform-validate", run_id=2)]


def judge(runs: list[dict[str, object]], required: list[str] | None = None, total: int | None = None) -> mc.Verdict:
    return mc.verdict(REQ if required is None else required, runs, len(runs) if total is None else total)


def test_all_green_is_clear() -> None:
    assert judge(green()) == mc.Verdict(mc.CLEAR)


def test_one_failure_refuses_naming_it() -> None:
    v = judge([run("pr-validate", "failure"), run("terraform-validate", run_id=2)])
    assert v.kind == mc.REFUSE and len(v.reasons) == 1 and "pr-validate" in v.reasons[0] and "failure" in v.reasons[0]


def test_other_conclusions_refuse() -> None:
    for conclusion in ("skipped", "neutral", "cancelled", "timed_out", "action_required", "stale"):
        v = judge([run("pr-validate", conclusion), run("terraform-validate", run_id=2)])
        assert v.kind == mc.REFUSE and conclusion in v.reasons[0]


def test_newer_pending_rerun_over_older_success_refuses() -> None:
    old = run("pr-validate", started="2026-11-12T10:00:00Z", run_id=1)
    for status in ("queued", "in_progress"):
        newer = run("pr-validate", None, status, started="2026-11-12T11:00:00Z", run_id=5)
        v = judge([old, newer, run("terraform-validate", run_id=2)])
        assert v.kind == mc.REFUSE and status in v.reasons[0]


def test_older_failure_under_newer_success_is_clear_and_ties_break_by_id() -> None:
    fail = run("pr-validate", "failure", started="2026-11-12T10:00:00Z", run_id=1)
    ok = run("pr-validate", started="2026-11-12T11:00:00Z", run_id=2)
    assert judge([fail, ok, run("terraform-validate", run_id=3)]).kind == mc.CLEAR
    tie_fail = run("pr-validate", "failure", started="2026-11-12T10:00:00Z", run_id=9)
    tie_ok = run("pr-validate", started="2026-11-12T10:00:00Z", run_id=8)
    assert judge([tie_ok, tie_fail, run("terraform-validate", run_id=3)]).kind == mc.REFUSE


def test_missing_run_refuses() -> None:
    v = judge([run("pr-validate")])
    assert v.kind == mc.REFUSE and "terraform-validate" in v.reasons[0]


def test_other_app_run_counts_as_missing() -> None:
    v = judge([run("pr-validate", app="some-app"), run("terraform-validate", run_id=2)])
    assert v.kind == mc.REFUSE and "pr-validate" in v.reasons[0]


def test_unknown_required_is_unavailable() -> None:
    assert judge(green(), required=[]).kind == mc.UNAVAILABLE
    assert mc.verdict(None, green(), 2).kind == mc.UNAVAILABLE


def test_partial_read_is_unavailable() -> None:
    assert judge(green(), total=150).kind == mc.UNAVAILABLE


def test_non_required_failure_is_clear() -> None:
    assert judge([*green(), run("lint", "failure", run_id=7)]).kind == mc.CLEAR


def test_contexts_from_two_rules_are_both_required() -> None:
    required = sorted({"pr-validate"} | {"terraform-validate"})
    assert judge([run("pr-validate")], required=required).kind == mc.REFUSE


def test_null_started_at_outranks_a_completed_success() -> None:
    queued = run("pr-validate", None, "queued", started=None, run_id=3)
    assert judge([run("pr-validate", run_id=1), queued, run("terraform-validate", run_id=2)]).kind == mc.REFUSE


def test_run_without_an_app_object_is_never_a_github_actions_run() -> None:
    bare = {"name": "pr-validate", "status": "completed", "conclusion": "success", "started_at": None, "id": 1}
    assert judge([bare, run("terraform-validate", run_id=2)]).kind == mc.REFUSE


def _config(code: str = "in_session", scout: str = "in_session", critic: str = "in_session", **over: object) -> str:
    rows = [
        {"id": "gates.code_reviewer.verdict_source", "defaults": {"local": code, "cloud": code}},
        {"id": "gates.decision_scout.verdict_source", "defaults": {"local": scout, "cloud": scout}},
        {"id": "gates.plan_critic.verdict_source", "defaults": {"local": critic, "cloud": critic}},
    ]
    for row in rows:
        row.update(over.get(str(row["id"]), {}))  # type: ignore[call-overload]
    return yaml.safe_dump({"settings": rows})


def test_persona_check_name_rule() -> None:
    assert mc.persona_check_name("plan_critic") == "persona-verdict/plan_critic"


def test_verdict_sources_reads_all_in_session() -> None:
    assert mc.verdict_sources(_config()) == dict.fromkeys(mc.PERSONA_CLASSES, "in_session")


def test_verdict_sources_unparseable() -> None:
    assert isinstance(mc.verdict_sources("settings: [unclosed"), str)
    assert isinstance(mc.verdict_sources("- a list"), str)


def test_verdict_sources_no_rows_reads_in_session() -> None:
    assert mc.verdict_sources(yaml.safe_dump({"settings": [{"id": "x"}]})) == dict.fromkeys(mc.PERSONA_CLASSES, "in_session")


def test_verdict_sources_missing_row() -> None:
    cfg = yaml.safe_load(_config())
    cfg["settings"].pop()
    assert "gates.plan_critic.verdict_source has no row" in str(mc.verdict_sources(yaml.safe_dump(cfg)))


def test_a_persona_without_a_row_yet_reads_in_session_and_its_row_wins_once_there() -> None:
    assert mc.ROWLESS_PERSONAS < set(mc.PERSONA_CLASSES)
    for persona in mc.ROWLESS_PERSONAS:
        assert f"gates.{persona}." not in _config()
        assert mc.verdict_sources(_config())[persona] == "in_session"  # type: ignore[index]
        assert mc.advisory_runs(_config(), persona) == ("enabled", "")
        cfg = yaml.safe_load(_config())
        cfg["settings"].append({"id": f"gates.{persona}.verdict_source", "defaults": {"local": "actions", "cloud": "actions"}})
        assert mc.verdict_sources(yaml.safe_dump(cfg))[persona] == "actions"  # type: ignore[index]


def test_verdict_sources_unknown_persona() -> None:
    cfg = yaml.safe_load(_config())
    cfg["settings"].append({"id": "gates.plan_agent.verdict_source", "defaults": {"local": "actions", "cloud": "actions"}})
    assert "plan_agent" in str(mc.verdict_sources(yaml.safe_dump(cfg)))


def test_verdict_sources_duplicated_row() -> None:
    cfg = yaml.safe_load(_config())
    cfg["settings"].append(dict(cfg["settings"][0]))
    assert "more than once" in str(mc.verdict_sources(yaml.safe_dump(cfg)))


def test_verdict_sources_bad_value() -> None:
    assert "not in_session or actions" in str(mc.verdict_sources(_config(code="both")))


def test_verdict_sources_local_differs_from_cloud() -> None:
    cfg = yaml.safe_load(_config())
    cfg["settings"][0]["defaults"] = {"local": "actions", "cloud": "in_session"}
    assert "differs" in str(mc.verdict_sources(yaml.safe_dump(cfg)))


def test_pr_class() -> None:
    assert mc.pr_class(["docs/plans/PLAN-x.yaml"]) == "plan"
    assert mc.pr_class(["docs/plans/PLAN-x.yaml", "scripts/a.py"]) == "code"
    assert mc.pr_class(["scripts/a.py"]) == "code"
    assert mc.pr_class([]) == "code"
    assert mc.pr_class(None) == "code"


def test_persona_class_sorts_proof_only_diffs() -> None:
    proof = "docs/plans/proof/x-1.yaml"
    assert mc.persona_class([proof]) == "proof"
    assert mc.persona_class([proof, "docs/plans/proof/y.yaml"]) == "proof"
    assert mc.persona_class([proof, "docs/plans/PLAN-x.yaml"]) == "plan"
    assert mc.persona_class([proof, "scripts/a.py"]) == "code"
    for bad in ("docs/plans/proof/a/b.yaml", "docs/plans/proof/X.yaml", "docs/plans/proof/x.txt", "docs/plans/proof/x.yaml\n"):
        assert mc.persona_class([bad]) == "plan"
    assert mc.persona_class([]) == "code" and mc.persona_class(None) == "code"
    assert mc.persona_class(["docs/plans/proof/gone.yaml", proof]) == "proof"
    assert mc.persona_class([proof, "scripts/x.py"]) == "code"
    every = mc.verdict_sources(_config(scout="actions", critic="actions"))
    assert mc.persona_checks(every, "proof") == []


def test_persona_class_sorts_a_closing_list_on_its_own() -> None:
    listed = "docs/plans/closing-lists/2027-01-04.yaml"
    assert mc.persona_class([listed]) == "closing_list"
    assert mc.persona_class([listed, "docs/plans/PLAN-x.yaml"]) == "plan"
    assert mc.persona_class([listed, "scripts/a.py"]) == "code"
    assert mc.persona_class(["docs/plans/closing-lists/next.yaml"]) == "plan"


def test_persona_checks_per_class() -> None:
    both = mc.verdict_sources(_config(scout="actions", critic="actions"))
    assert mc.persona_checks(both, "plan") == ["persona-verdict/decision_scout", "persona-verdict/plan_critic"]
    assert mc.persona_checks(both, "code") == []
    one = mc.verdict_sources(_config(code="actions"))
    assert mc.persona_checks(one, "code") == ["persona-verdict/code_reviewer"]
    assert mc.persona_checks(one, "plan") == []
    assert mc.persona_checks(mc.verdict_sources(_config()), "code") == []


def test_switch_backs() -> None:
    actions = mc.verdict_sources(_config(code="actions"))
    plain = mc.verdict_sources(_config())
    assert mc.switch_backs(actions, plain) == ["code_reviewer"]
    assert mc.switch_backs(plain, actions) == []
    assert mc.switch_backs(actions, actions) == []


def test_no_persona_is_restricted_to_ready_heads() -> None:
    from scripts.personas import route

    for klass in sorted(set(mc.PERSONA_CLASSES.values())):
        assert route._persona_set(klass) == {p for p, c in mc.PERSONA_CLASSES.items() if c == klass}
    assert route.route([{"filename": "docs/plans/PLAN-x.yaml", "status": "added"}], False, True, "o/r", "h", "b", "t") == [
        "decision_scout",
        "plan_critic",
    ]
    assert route.route([{"filename": "docs/plans/PLAN-x.yaml", "status": "added"}], False, False, "o/r", "h", "b", "t") == [
        "decision_scout",
        "plan_critic",
    ]


_CODE = "persona-verdict/code_reviewer"
_APP = 900001


def app_run(
    name: str, app_id: object = _APP, conclusion: str = "success", run_id: int = 1, started: str = "2026-11-17T10:00:00Z"
):
    return {
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": started,
        "id": run_id,
        "app": {"slug": "verdict-app", "id": app_id},
    }


def _cfg(*rows: str) -> str:
    return "settings:\n" + "".join(rows)


def _row(defaults: str) -> str:
    return f"  - id: gates.verdict_app.app_id\n    defaults: {defaults}\n"


def test_positive_int_row_reads_the_agent_user_row() -> None:
    def agent(defaults: str) -> str:
        return f"settings:\n  - id: {mc.AGENT_USER_ROW}\n    defaults: {defaults}\n"

    assert mc.positive_int_row(agent("{local: null, cloud: null}"), mc.AGENT_USER_ROW) is None
    assert mc.positive_int_row(agent("{local: 42, cloud: 42}"), mc.AGENT_USER_ROW) == 42
    dup = agent("{local: 1, cloud: 1}") + agent("{local: 1, cloud: 1}")[len("settings:\n") :]
    assert mc.positive_int_row(dup, mc.AGENT_USER_ROW) == f"{mc.AGENT_USER_ROW} appears more than once"
    both = agent("{local: 42, cloud: 42}") + f"  - id: {mc.VERDICT_APP_ROW}\n    defaults: {{local: 7, cloud: 7}}\n"
    assert mc.positive_int_row(both, mc.AGENT_USER_ROW) == 42
    assert mc.positive_int_row(both, mc.VERDICT_APP_ROW) == 7
    assert mc.positive_int_row(_cfg("  - id: other\n"), mc.AGENT_USER_ROW) is None
    twice = _cfg(_row("{local: 1, cloud: 1}") + _row("{local: 1, cloud: 1}"))
    assert mc.verdict_app_id(twice) == "gates.verdict_app.app_id appears more than once"


def test_verdict_app_id_reads_the_row() -> None:
    assert mc.verdict_app_id(_cfg("  - id: other\n")) is None
    assert mc.verdict_app_id(_cfg(_row("{local: null, cloud: null}"))) is None
    assert mc.verdict_app_id(_cfg(_row("{local: 42, cloud: 42}"))) == 42


@pytest.mark.parametrize(
    "text",
    [
        "a: [",
        "other: 1\n",
        _cfg(_row("{local: 1, cloud: 1}"), _row("{local: 1, cloud: 1}")),
        _cfg(_row("{local: 1, cloud: 2}")),
        _cfg(_row("{local: '1', cloud: '1'}")),
        _cfg(_row("{local: true, cloud: true}")),
        _cfg(_row("{local: 0, cloud: 0}")),
        _cfg(_row("{local: -1, cloud: -1}")),
        _cfg(_row("{local: null, cloud: 4}")),
    ],
    ids=["unparseable", "no-settings", "duplicate", "split", "string", "bool", "zero", "negative", "null-vs-int"],
)
def test_verdict_app_id_reasons(text: str) -> None:
    assert isinstance(mc.verdict_app_id(text), str)


@pytest.mark.parametrize(
    ("runs", "pin", "kind", "needle"),
    [
        ([app_run(_CODE)], _APP, mc.CLEAR, ""),
        ([run(_CODE, app="github-actions")], _APP, mc.REFUSE, "no run by the verdict App (app id 900001)"),
        ([app_run(_CODE), run(_CODE, "failure", run_id=5, started="2026-11-17T12:00:00Z")], _APP, mc.CLEAR, ""),
        (
            [app_run(_CODE), app_run(_CODE, conclusion="failure", run_id=2, started="2026-11-17T11:00:00Z")],
            _APP,
            mc.REFUSE,
            "concluded failure",
        ),
        (
            [app_run(_CODE, conclusion="failure", run_id=1), app_run(_CODE, run_id=2, started="2026-11-17T11:00:00Z")],
            _APP,
            mc.CLEAR,
            "",
        ),
        ([app_run(_CODE)], None, mc.REFUSE, "has no verdict App"),
        ([app_run(_CODE, app_id=True)], 1, mc.REFUSE, "no run by the verdict App"),
        ([{**app_run(_CODE), "app": {"slug": "x"}}], _APP, mc.REFUSE, "no run by the verdict App"),
    ],
    ids=[
        "app-ok",
        "forged-ignored",
        "foreign-fail-ignored",
        "newest-app-failed",
        "newest-app-ok",
        "empty-pin",
        "bool-id",
        "no-id",
    ],
)
def test_pinned_name_counts_only_the_app(runs: list[dict[str, object]], pin: int | None, kind: str, needle: str) -> None:
    result = mc.verdict([_CODE], runs, len(runs), pins={_CODE: pin})
    assert result.kind == kind
    assert needle in " ".join(result.reasons)


def test_an_unpinned_name_keeps_the_slug_rule() -> None:
    runs = green()
    assert mc.verdict(REQ, runs, 2, pins={_CODE: _APP}) == mc.Verdict(mc.CLEAR)


@pytest.mark.parametrize(
    ("base", "head", "changed"), [(None, 5, True), (5, None, True), (5, 6, True), (5, 5, False), (None, None, False)]
)
def test_app_id_changed(base: int | None, head: int | None, changed: bool) -> None:
    assert mc.app_id_changed(base, head) is changed


@pytest.mark.parametrize("app", [7, None])
def test_persona_pins_cover_every_persona_name(app: int | None) -> None:
    names = [mc.persona_check_name(p) for p in mc.PERSONA_CLASSES]
    pins = mc.persona_pins([*names, "pr-validate", "persona-verdict/code_reviewr", f"{names[0]}-x"], app)
    assert pins == dict.fromkeys(names, app)


def test_fingerprint_personas_are_plan_class() -> None:
    assert mc.FINGERPRINT_PERSONAS
    assert all(mc.PERSONA_CLASSES.get(p) == "plan" for p in mc.FINGERPRINT_PERSONAS)


def test_trigger_keyed_personas_are_a_closed_plan_class_list() -> None:
    assert mc.TRIGGER_KEYED_PERSONAS == frozenset({"decision_scout", "plan_critic"})  # count-coupling-ok: a closed allowlist
    assert all(mc.PERSONA_CLASSES.get(p) == "plan" for p in mc.TRIGGER_KEYED_PERSONAS)


def test_persona_pins_pin_the_gate_check_to_the_verdict_app() -> None:
    assert mc.persona_pins([mc.GATE_CHECK, "pr-validate"], 7) == {mc.GATE_CHECK: 7}
    unpinned = [run(mc.GATE_CHECK)]
    assert mc.verdict([mc.GATE_CHECK], unpinned, 1, pins={mc.GATE_CHECK: 7}).kind == mc.REFUSE


def _advisory(*defaults: str, persona: str = "code_reviewer") -> str:
    return _cfg(*(f"  - id: gates.{persona}.advisory_runs\n    defaults: {d}\n" for d in defaults))


def test_advisory_runs_reads_enabled_disabled_absent_and_bad_rows() -> None:
    on, off = "{local: enabled, cloud: enabled}", "{local: disabled, cloud: disabled}"
    read = lambda text: mc.advisory_runs(text, "code_reviewer")[0]  # noqa: E731
    assert read(_advisory(on)) == "enabled" and read(_advisory(off)) == "disabled"
    assert read("settings: []\n") == "enabled"
    for text in (
        "a: [",
        "other: 1\n",
        _advisory(on, on),
        _advisory("{local: enabled, cloud: disabled}"),
        _advisory("{local: on, cloud: on}"),
    ):
        state, reason = mc.advisory_runs(text, "code_reviewer")
        assert state == "bad" and reason

    bad = _advisory("{local: off, cloud: off}")
    assert mc.runs_switched_off(_advisory(on), _advisory(off)) == ["code_reviewer"]
    assert mc.runs_switched_off(_advisory(on), bad) == ["code_reviewer"]
    assert mc.runs_switched_off(_advisory(off), bad) == ["code_reviewer"]
    assert mc.runs_switched_off("settings: []\n", _advisory(off)) == ["code_reviewer"]
    for base, head in ((_advisory(off), _advisory(on)), (_advisory(off), _advisory(off)), (bad, bad)):
        assert mc.runs_switched_off(base, head) == []


_CRITIC = "persona-verdict/plan_critic"


def _judged(ident: int, title: str, conclusion: str) -> dict[str, object]:
    return app_run(_CRITIC, conclusion=conclusion, run_id=ident, started=f"2026-12-0{ident}T10:00:00Z") | {
        "output": {"title": title}
    }


_REVISE = ("verdict REVISE", "failure")
_PROCEED = ("verdict PROCEED", "success")
_NO_RESULT = ("no result", "failure")
_OVERRIDDEN = ("REVISE overridden by op", "success")


@pytest.mark.parametrize(
    ("history", "kind"),
    [
        ((_REVISE, _PROCEED), mc.REFUSE),
        ((_REVISE, _NO_RESULT, _PROCEED), mc.REFUSE),
        ((_PROCEED, _REVISE, _PROCEED), mc.REFUSE),
        ((_NO_RESULT, _PROCEED), mc.CLEAR),
        ((_REVISE, _OVERRIDDEN), mc.CLEAR),
        ((_REVISE, _PROCEED, _OVERRIDDEN), mc.CLEAR),
        ((_OVERRIDDEN, _REVISE), mc.REFUSE),
    ],
)
def test_a_later_proceed_on_the_same_head_does_not_clear_a_revise(history: tuple[tuple[str, str], ...], kind: str) -> None:
    runs = [_judged(i, title, conclusion) for i, (title, conclusion) in enumerate(history, 1)]
    result = mc.verdict([_CRITIC], runs, len(runs), pins={_CRITIC: _APP})
    assert result.kind == kind
    held = kind == mc.REFUSE and history[-1][1] == "success"
    assert any("a later run does not clear it" in r for r in result.reasons) == held


def test_only_a_pinned_persona_check_holds_an_earlier_verdict() -> None:
    gate = [
        dict(_judged(1, *_REVISE), name=mc.GATE_CHECK),
        dict(_judged(2, "persona gate passed", "success"), name=mc.GATE_CHECK),
    ]
    gate[0]["output"] = {"title": "persona gate failed"}
    assert mc.verdict([mc.GATE_CHECK], gate, 2, pins={mc.GATE_CHECK: _APP}).kind == mc.CLEAR
    unpinned = [run("pr-validate", "failure", run_id=1) | {"output": {"title": "verdict REVISE"}}]
    unpinned.append(run("pr-validate", started="2026-12-02T10:00:00Z", run_id=2) | {"output": {"title": "verdict PROCEED"}})
    assert mc.verdict(["pr-validate"], unpinned, 2).kind == mc.CLEAR


def test_post_verdict_titles_hold_or_release_as_the_rule_reads_them() -> None:
    root = Path(__file__).resolve().parents[1]
    assert route.VERDICT_TITLE is mc.VERDICT_TITLE

    def judged(verdict: str) -> str:
        result = {"route": "canary_persona", "exit_code": 0, "stdout": json.dumps({"verdict": verdict})}
        with patch.object(execute, "schema_for", return_value={"type": "object"}):
            return post_verdict.judge(root, "canary_persona", result, True)[1]

    approved = {"approver": "op", "approved_at": "2026-12-22T00:00:00Z", "url": "u", "run_id": "1"}
    released = post_verdict._override_form(approved, "REVISE", ["x"], "record")[0]
    dispositioned = post_verdict._override_form(approved, "FLAGS_FOUND", ["x"], "record")[0]
    revise = _judged(1, judged("REVISE"), "failure")
    assert judged("REVISE").startswith(mc.VERDICT_TITLE) and judged("PROCEED").startswith(mc.VERDICT_TITLE)
    assert not post_verdict.judge(root, "canary_persona", None, True)[1].startswith(mc.VERDICT_TITLE)
    for title in (released, dispositioned):
        later = _judged(2, title, "success")
        assert mc.standing([revise, later]) is later
    assert mc.standing([revise, _judged(2, judged("PROCEED"), "success")]) is revise
    for output in (None, "x", {"title": None}, {"title": 5}):
        untitled = _judged(2, "", "success") | {"output": output}
        assert mc.standing([revise, untitled]) is revise
        bare = revise | {"output": output}
        later = _judged(2, judged("PROCEED"), "success")
        assert mc.standing([bare, later]) is later
    assert mc.standing([]) is None
