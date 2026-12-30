"""The dual-run read-back keys persona-verdict runs by the head sha in the run title (rec-5773)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scripts.persona_contracts import findings_read
from scripts.personas.dual_run import __main__ as tool
from scripts.personas.dual_run import pairing, registration
from scripts.personas.dual_run.judge import Review
from tests.personas.dual_run_fakes import BASE_SHA, FakeGet, _commit, sha, verdict_run

PERSONA = "code_reviewer"
ROOT = Path(__file__).resolve().parents[2]
BASE = registration.parse_row((ROOT / registration.PATH).read_text(encoding="utf-8"), PERSONA)
H1, H2, H3, H4 = sha("a1"), sha("a2"), sha("a3"), sha("a4")


def _review(ref: str) -> Review:
    return Review(
        run_ref=ref, verdict="PROCEED", findings=(), definition_sha256="d" * 64, served_model="m", dirty=False, parsed=True
    )


def _index(get: FakeGet, day_from: str, day_to: str) -> dict[str, list[dict[str, Any]]]:
    return tool.verdict_run_index(get, "o/r", day_from, day_to)


def test_workflow_run_verdicts_keyed_by_title_head_sha_keep_non_tip_heads() -> None:
    runs = [
        verdict_run(H1, "2026-11-27T10:00:00Z"),
        verdict_run(H3, "2026-11-27T11:00:00Z", event="pull_request", head_branch="claude/x", head_sha=H3),
        verdict_run(H4, "2026-11-28T10:00:00Z"),
    ]
    commits = [
        _commit(H1, "2026-11-27T09:00:00Z"),
        _commit(H2, "2026-11-27T09:30:00Z"),
        _commit(H3, "2026-11-27T10:30:00Z"),
        _commit(H4, "2026-11-28T09:00:00Z"),
    ]
    get = FakeGet(commits, tip=H4, verdict_runs=runs)
    index = _index(get, "2026-11-27", "2026-11-28")
    assert set(index) == {H1, H4}
    facts = tool.pr_facts(
        get,
        "o/r",
        7,
        {H1: [_review("litellm:gha:1/1/r")]},
        {H1: [_review("i1")], H2: [_review("i2")]},
        index,
        tool._single(get, "/repos/o/r/pulls/7"),
    )
    assert [h.sha for h in facts.heads] == [H1, H4]
    assert facts.heads[0].runs and facts.heads[0].actions_created_at == pytest.approx(tool.epoch("2026-11-27T10:00:00Z"))
    paired = pairing.pair_pr(facts, pairing.Context(BASE, ("claude/",), lambda _t: "enabled"))
    assert [(r.head_sha, r.outcome) for r in paired][0] == (H1, "agree")


def test_window_runs_map_to_prs_by_title_head_sha() -> None:
    runs = [verdict_run(H1, "2026-11-28T10:00:00Z"), verdict_run(H4, "2026-11-28T12:00:00Z")]
    get = FakeGet([], tip=H4, verdict_runs=runs, commit_pulls={H1: [7], H4: [7, 9], BASE_SHA: [99]})
    numbers, first, index, _ = tool.window_pr_numbers(get, "o/r", "2026-11-28", "2026-11-28")
    assert numbers == [7, 9] and set(index) == {H1, H4}
    assert first[7] == pytest.approx(tool.epoch("2026-11-28T10:00:00Z"))
    assert first[9] == pytest.approx(tool.epoch("2026-11-28T12:00:00Z"))
    assert not any(f"/commits/{BASE_SHA}/" in p for p in get.paths)


def _stub_run(monkeypatch: pytest.MonkeyPatch, get: FakeGet) -> list[tuple[Any, ...]]:
    from scripts.telemetry_capture import read_route

    ranges: list[tuple[Any, ...]] = []
    reg = registration.Registration(PERSONA, BASE, "0" * 64, ())
    monkeypatch.setattr(tool, "_github_get", get)
    monkeypatch.setattr(tool, "make_git", lambda root: None)
    monkeypatch.setattr(tool.registration, "load_registration", lambda git, persona: reg)
    monkeypatch.setattr(tool.pairing, "branch_prefixes", lambda git: ("claude/",))
    monkeypatch.setattr(tool.pairing, "advisory_reader", lambda git, persona: lambda _t: "enabled")
    monkeypatch.setattr(tool.count, "main_resets", lambda git, persona: [])
    monkeypatch.setattr(tool, "tree_hash", lambda *a: None)
    monkeypatch.setattr(tool, "read_back", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(findings_read, "verdict_app_id", lambda root: 1)
    monkeypatch.setattr(findings_read, "read_actions", lambda *a: (ranges.append(a[3:5]) or [], []))
    monkeypatch.setattr(findings_read, "read_in_session", lambda *a: ranges.append(("in_session", *a[2:4])) or [])
    monkeypatch.setattr(read_route, "make_routed_reader", lambda profile: type("R", (), {"named": None})())
    monkeypatch.setattr(read_route, "content_reader", lambda profile: None)
    return ranges


def test_the_run_index_is_listed_once_and_never_by_head_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = [
        verdict_run(H1, "2026-11-27T10:00:00Z"),
        verdict_run(H4, "2026-11-28T10:00:00Z"),
        verdict_run(H4, "2026-11-28T11:00:00Z", event="push", head_branch="claude/x"),
    ]
    commits = [_commit(H1, "2026-11-27T09:00:00Z"), _commit(H4, "2026-11-28T09:00:00Z")]
    get = FakeGet(commits, tip=H4, verdict_runs=runs, commit_pulls={H4: [7]}, pr_created_at="2026-11-27T08:00:00Z")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    ranges = _stub_run(monkeypatch, get)
    assert tool.run(PERSONA, "2026-11-28", "2026-11-29", None) == {"ok": True}
    assert ranges and ranges[0][0] == "2026-11-27"
    assert not any("persona-verdict.yml/runs?head_sha=" in p for p in get.paths)
    for day in ("2026-11-27", "2026-11-28", "2026-11-29"):
        assert (
            sum(p.startswith(f"/repos/o/r/actions/workflows/persona-verdict.yml/runs?created={day}&") for p in get.paths) == 1
        )


def test_a_truncated_index_day_is_listing_not_complete() -> None:
    get = FakeGet([], tip=H4, verdict_runs=[verdict_run(H1, "2026-11-28T10:00:00Z")], total_count={"2026-11-28": 150})
    with pytest.raises(findings_read.ReadError, match="listing_not_complete"):
        _index(get, "2026-11-28", "2026-11-28")


def _spy_read_back(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def spy(*a: Any, **k: Any) -> dict[str, Any]:
        seen.update(k)
        return {"ok": True}

    monkeypatch.setattr(tool, "read_back", spy)
    return seen


def test_a_pr_merged_after_day_to_is_read_through_its_merge_day(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = [verdict_run(H1, "2026-11-27T10:00:00Z"), verdict_run(H4, "2026-11-28T10:00:00Z")]
    commits = [_commit(H1, "2026-11-27T09:00:00Z"), _commit(H4, "2026-11-28T09:00:00Z")]
    get = FakeGet(commits, tip=H4, verdict_runs=runs, commit_pulls={H1: [7]}, pr_created_at="2026-11-27T08:00:00Z")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    ranges = _stub_run(monkeypatch, get)
    seen = _spy_read_back(monkeypatch)
    monkeypatch.setattr(tool, "read_day", lambda: "2026-11-30")
    assert tool.run(PERSONA, "2026-11-27", "2026-11-27", None) == {"ok": True}
    assert [r for r in ranges if r[0] != "in_session"][0] == ("2026-11-27", "2026-11-28")
    assert [r for r in ranges if r[0] == "in_session"][0][-1] == "2026-11-28"
    assert seen["window"] == {"day_from": "2026-11-27", "day_to": "2026-11-27", "read_through": "2026-11-28"}
    assert seen["until"] == tool.epoch("2026-11-29T00:00:00Z")
    for day in ("2026-11-27", "2026-11-28"):
        assert (
            sum(p.startswith(f"/repos/o/r/actions/workflows/persona-verdict.yml/runs?created={day}&") for p in get.paths) == 1
        )


def test_an_open_pr_is_read_through_the_read_day(monkeypatch: pytest.MonkeyPatch) -> None:
    runs = [verdict_run(H1, "2026-11-27T10:00:00Z")]
    commits = [_commit(H1, "2026-11-27T09:00:00Z")]
    kwargs = {"commit_pulls": {H1: [7]}, "pr_created_at": "2026-11-27T08:00:00Z"}
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(tool, "read_day", lambda: "2026-11-29")
    opened = FakeGet(commits, tip=H1, verdict_runs=runs, pr_state="open", merged_at=None, closed_at=None, **kwargs)
    _stub_run(monkeypatch, opened)
    seen = _spy_read_back(monkeypatch)
    tool.run(PERSONA, "2026-11-27", "2026-11-27", None)
    assert seen["window"]["read_through"] == "2026-11-29"
    ended = FakeGet(
        commits, tip=H1, verdict_runs=runs, merged_at="2026-11-27T12:00:00Z", closed_at="2026-11-27T12:00:00Z", **kwargs
    )
    _stub_run(monkeypatch, ended)
    seen = _spy_read_back(monkeypatch)
    tool.run(PERSONA, "2026-11-27", "2026-11-27", None)
    assert seen["window"]["read_through"] == "2026-11-27"


def test_a_findings_read_change_on_main_resets_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.personas.dual_run import count

    assert count.FINDINGS_READ in count.WATCHED
    blobs = {"c1": "aaa", "c2": "aaa", "c3": "bbb"}

    def fake_tree(git: Any, rev: str, path: str) -> str | None:
        return blobs[rev] if path == count.FINDINGS_READ else "same"

    monkeypatch.setattr(count, "tree_hash", fake_tree)
    monkeypatch.setattr(count, "show", lambda git, rev, path: None)
    monkeypatch.setattr(count, "selection_at", lambda git, rev, persona: "same")
    monkeypatch.setattr(count, "commits", lambda git, paths: [("c1", 1), ("c2", 2), ("c3", 3)])
    assert count.main_resets(None, PERSONA) == [3.0]  # type: ignore[arg-type]


def _head(sha_: str) -> tool.HeadFacts:
    return tool.HeadFacts(sha=sha_, committed_at=0.0)


def _pr(number: int, *shas: str) -> tool.PrFacts:
    return tool.PrFacts(number, "claude/x", "open", None, None, (), [_head(s) for s in shas])


def test_an_abbreviated_subject_sha_keys_the_pr_head_it_uniquely_prefixes() -> None:
    short, full = _review("short"), _review("full")
    prs = [_pr(1, H1, H2), _pr(2, H3)]
    full_list = [full]
    prs[1].heads[0].in_session = full_list
    in_session = {H1[:8]: [short], H3: full_list}
    tool.key_abbreviated(prs, in_session)
    assert prs[0].heads[0].in_session == [short] and prs[0].heads[0].in_session[0] is short
    assert prs[0].heads[1].in_session == []
    assert prs[1].heads[0].in_session == [full]


def test_an_ambiguous_or_unmatched_short_sha_stays_unkeyed() -> None:
    twin = H1[:10] + "ff" + "0" * 28
    prs = [_pr(1, H1, twin), _pr(2, H2)]
    in_session = {
        H1[:7]: [_review("ambiguous")],
        H1[:6]: [_review("too_short")],
        "bbbbbbbb": [_review("no_head")],
        sha("c3"): [_review("full_no_head")],
    }
    tool.key_abbreviated(prs, in_session)
    assert all(h.in_session == [] for pr in prs for h in pr.heads)
    shared = [_pr(1, H1), _pr(2, H1)]
    keyed = [_review("full_key")]
    shared[0].heads[0].in_session = keyed
    tool.key_abbreviated(shared, {H1: keyed, H1[:8]: [_review("short")]})
    assert [r.run_ref for r in shared[0].heads[0].in_session] == ["full_key", "short"]
    assert [r.run_ref for r in shared[1].heads[0].in_session] == ["short"]
    assert [r.run_ref for r in keyed] == ["full_key"]


def test_window_facts_attaches_an_abbreviated_in_session_review(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.persona_contracts.findings import FindingRow

    runs = [verdict_run(H1, "2026-11-27T10:00:00Z")]
    commits = [_commit(H1, "2026-11-27T09:00:00Z")]
    get = FakeGet(commits, tip=H1, verdict_runs=runs, commit_pulls={H1: [7]}, pr_created_at="2026-11-27T08:00:00Z")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    _stub_run(monkeypatch, get)
    row = FindingRow(
        None, None, "r1", 0, findings_read._registry_keys()[PERSONA], "d" * 64, "in_session", "verdict", "PROCEED",
        None, None, None, None, H1[:8], False, "parsed", 3, "ev-1", "run-1", "ok", None, "m",
    )  # fmt: skip
    monkeypatch.setattr(findings_read, "read_in_session", lambda *a: [row])
    win = tool.window_facts(PERSONA, "2026-11-27", "2026-11-27", None)
    heads = [h for pr in win.prs for h in pr.heads]
    assert [h.sha for h in heads] == [H1]
    assert [r.run_ref for r in heads[0].in_session] == ["run-1"]


def test_an_abbreviated_round_is_ordered_by_source_event_id_not_list_position() -> None:
    early = Review(
        run_ref="early", verdict="PROCEED", findings=(), definition_sha256="d" * 64, served_model="m", dirty=False,
        parsed=True, source_event_id="ev-1",
    )  # fmt: skip
    late = Review(
        run_ref="late", verdict="PROCEED", findings=(), definition_sha256="d" * 64, served_model="m", dirty=False,
        parsed=True, source_event_id="ev-9",
    )  # fmt: skip
    prs = [_pr(1, H1)]
    prs[0].heads[0].in_session = [late]
    tool.key_abbreviated(prs, {H1[:8]: [early]})
    kept, dropped = pairing.original_rounds(prs[0].heads[0])
    assert [r.run_ref for r in kept] == ["early", "late"] and dropped == 0
    assert pairing.in_session_side(prs[0].heads[0])[0] is early
