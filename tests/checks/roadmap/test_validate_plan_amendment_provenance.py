"""Mirror test for validate_plan_amendment_provenance (rec-6349), on real git history in a scratch repository."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.checks import registry
from scripts.checks.roadmap import _manifest
from scripts.checks.roadmap import validate_plan_amendment_provenance as module
from tests.fixtures.contract_comments import comment_above

_REPO = Path(__file__).resolve().parents[3]
_CONTRACT = "docs/contracts/implement-scope-boundary.yaml"
_PLAN = "docs/plans/PLAN-demo.yaml"
_REASON = module.HANDOVER + "the first planner's thread is closed, the coordinator gave the plan to a new planner"
PLANNER, BUILDER, OTHER = "01Planner", "01Builder", "01Other"


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root

    @classmethod
    def create(cls, root: Path) -> Repo:
        made = cls(root)
        made.git("init", "-q", "-b", "work")
        for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
            made.git("config", key, value)
        (root / _CONTRACT).parent.mkdir(parents=True)
        shutil.copy(_REPO / _CONTRACT, root / _CONTRACT)
        made.commit(None)
        return made

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, encoding="utf-8").stdout

    def edit(self, **fields: object) -> None:
        path = self.root / _PLAN
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {"scope": ["a"], "context": ["x"]}
        path.write_text(yaml.safe_dump({**doc, **fields}), encoding="utf-8")

    def commit(self, session: str | None) -> None:
        trailer = f"\n\nClaude-Session: https://claude.ai/code/session_{session}" if session else ""
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", f"change{trailer}")

    def merged(self, session: str | None, **fields: object) -> None:
        self.edit(**fields)
        self.commit(session)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def judge(self, **environ: str) -> list[str]:
        failed: list[str] = []
        registry.pop_declaration()
        module.validate_plan_amendment_provenance(failed, root=self.root, environ=environ)
        return failed

    def outcome(self) -> tuple[str, int | None]:
        self.judge()
        found = registry.pop_declaration()
        assert found is not None
        return found.kind, found.count


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    for name in ("GITHUB_EVENT_NAME", "GITHUB_EVENT_BEFORE", "FULL_TIER_PREV", "FULL_TIER_LAST_GREEN"):
        monkeypatch.delenv(name, raising=False)
    made = Repo.create(tmp_path)
    made.merged(PLANNER, slug="demo")
    return made


class TestAmendment:
    def test_a_session_new_to_the_plan_fails(self, repo: Repo) -> None:
        repo.edit(scope=["a", "b"])
        repo.commit(BUILDER)
        (message,) = repo.judge()
        assert "neither created nor earlier amended" in message and "plan-defect report" in message
        assert repo.outcome() == ("examined", 1)

    @pytest.mark.parametrize("author", [PLANNER, OTHER])
    def test_the_creator_and_an_earlier_amender_pass(self, repo: Repo, author: str) -> None:
        repo.merged(OTHER, scope=["a", "b"])
        repo.edit(scope=["a", "b", "c"])
        repo.commit(author)
        assert repo.judge() == []

    def test_an_earlier_code_change_makes_no_owner(self, repo: Repo) -> None:
        (repo.root / "code.py").write_text("x = 1\n", encoding="utf-8")
        repo.merged(BUILDER, context=["x", "y"])
        repo.edit(scope=["a", "b"])
        repo.commit(BUILDER)
        assert len(repo.judge()) == 1

    def test_a_new_hand_over_line_passes_a_new_planner(self, repo: Repo) -> None:
        repo.edit(scope=["a", "b"], context=["x", _REASON])
        repo.commit(OTHER)
        assert repo.judge() == []

    @pytest.mark.parametrize(
        ("line", "said"),
        [
            (module.HANDOVER + "new planner", "gives no reason"),
            (_REASON + " session_01G2j5RhtxLYUK", "session or message id"),
            ("hand-over: the first planner's thread is closed", "add a context line"),
        ],
    )
    def test_a_line_that_says_too_little_or_names_an_id_fails(self, repo: Repo, line: str, said: str) -> None:
        repo.edit(scope=["a", "b"], context=["x", line])
        repo.commit(OTHER)
        (message,) = repo.judge()
        assert said in message

    def test_a_hand_over_line_already_on_main_does_not_serve_the_next_session(self, repo: Repo) -> None:
        repo.merged(OTHER, scope=["a", "b"], context=["x", _REASON])
        repo.edit(scope=["a"])
        repo.commit(BUILDER)
        (message,) = repo.judge()
        assert "add a context line" in message

    def test_beside_other_files_no_hand_over_line_helps(self, repo: Repo) -> None:
        (repo.root / "code.py").write_text("x = 1\n", encoding="utf-8")
        repo.edit(scope=["a", "b"], context=["x", _REASON])
        repo.commit(BUILDER)
        (message,) = repo.judge()
        assert "beside other files" in message

    def test_permitted_fields_are_no_amendment(self, repo: Repo) -> None:
        repo.edit(closes_criteria=["c1"], followon_recs=["rec-1"])
        repo.commit(BUILDER)
        assert repo.judge() == []

    def test_an_uncommitted_change_is_judged_by_the_running_session(self, repo: Repo) -> None:
        repo.edit(scope=["a", "b"])
        assert repo.judge() == []
        assert repo.judge(CLAUDE_CODE_REMOTE_SESSION_ID=f"cse_{PLANNER}") == []
        assert len(repo.judge(CLAUDE_CODE_REMOTE_SESSION_ID=f"cse_{BUILDER}")) == 1


class TestBuild:
    def _flip(self, repo: Repo, session: str) -> list[str]:
        (repo.root / "code.py").write_text("x = 1\n", encoding="utf-8")
        repo.edit(implementation_declared=True)
        repo.commit(session)
        return repo.judge()

    def test_a_build_that_amended_its_plan_fails_even_with_a_hand_over_line(self, repo: Repo) -> None:
        repo.merged(BUILDER, scope=["a", "b"], context=["x", _REASON])
        (message,) = self._flip(repo, BUILDER)
        assert "amended the plan in" in message and "another session lands the build" in message

    @pytest.mark.parametrize("builder", [BUILDER, PLANNER])
    def test_a_fresh_session_and_the_plans_creator_may_build(self, repo: Repo, builder: str) -> None:
        repo.merged(OTHER, scope=["a", "b"], context=["x", _REASON])
        repo.merged(PLANNER, scope=["a"])
        assert self._flip(repo, builder) == []

    def test_an_earlier_bookkeeping_change_is_no_amendment(self, repo: Repo) -> None:
        repo.merged(BUILDER, followon_recs=["rec-1"])
        assert self._flip(repo, BUILDER) == []


class TestNotJudged:
    def test_a_change_or_a_plan_without_a_trailer_is_noted(self, repo: Repo, capsys: pytest.CaptureFixture[str]) -> None:
        repo.edit(scope=["a", "b"])
        repo.commit(None)
        assert repo.judge() == [] and "this change names no session" in capsys.readouterr().out
        repo.git("rm", "-q", _PLAN)
        repo.commit(None)
        repo.merged(None, slug="demo")
        repo.edit(scope=["b"])
        repo.commit(BUILDER)
        assert repo.judge() == [] and "its creating commit names no session" in capsys.readouterr().out
        repo.edit(implementation_declared=True)
        repo.commit(BUILDER)
        assert repo.judge() == [] and "its creating commit names no session" in capsys.readouterr().out

    def test_a_malformed_trailer_value_counts_as_another_session(self, repo: Repo) -> None:
        repo.edit(scope=["a", "b"])
        repo.git("add", "-A")
        repo.git("commit", "-q", "--no-verify", "-m", "change\n\nClaude-Session: not-a-session-link")
        (message,) = repo.judge()
        assert "neither created nor earlier amended" in message

    def test_an_uncommitted_change_without_a_session_key_is_noted(
        self, repo: Repo, capsys: pytest.CaptureFixture[str]
    ) -> None:
        repo.edit(scope=["a", "b"])
        assert repo.judge() == [] and "this change names no session" in capsys.readouterr().out

    def test_an_implemented_plan_and_a_diff_without_plans_are_an_empty_domain(self, repo: Repo) -> None:
        assert repo.outcome() == ("examined", 0)
        repo.merged(BUILDER, implementation_declared=True)
        repo.edit(context=["later note"])
        repo.commit(OTHER)
        assert repo.judge() == [] and repo.outcome() == ("examined", 0)

    def test_after_the_merge_it_skips(self, repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
        repo.merged(BUILDER, scope=["a", "b"])
        monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
        assert repo.judge() == [] and repo.outcome() == ("skipped", None)

    def test_without_a_base_or_full_history_it_skips(self, repo: Repo, tmp_path_factory: pytest.TempPathFactory) -> None:
        repo.edit(scope=["a", "b"])
        repo.commit(BUILDER)
        clone = Repo(tmp_path_factory.mktemp("shallow"))
        clone.git("clone", "-q", "--depth=2", "-b", "work", f"file://{repo.root}", ".")
        clone.git("update-ref", "refs/remotes/origin/main", "HEAD~1")
        assert clone.judge() == [] and clone.outcome() == ("skipped", None)
        repo.git("update-ref", "-d", "refs/remotes/origin/main")
        assert repo.judge() == [] and repo.outcome() == ("skipped", None)

    def test_unreadable_history_or_plan_is_reported(self, repo: Repo) -> None:
        (repo.root / _PLAN).write_text("a: [", encoding="utf-8")
        repo.commit(BUILDER)
        assert "could not read the plans or their history" in repo.judge()[0]
        with pytest.raises(module._HistoryError):
            module._git(repo.root, "log", "no-such-ref")


def test_the_check_runs_in_both_tiers_whatever_the_diff_holds() -> None:
    entry = next(e for e in _manifest.ENTRIES if e.name == "validate_plan_amendment_provenance")
    assert entry.pre is True and not entry.pre_globs and entry.full_segment == "full_after_lint"


def test_the_contract_states_the_line_the_check_reads() -> None:
    text = (_REPO / _CONTRACT).read_text(encoding="utf-8")
    keys = ("sanction_rows", "implementing_plan_bookkeeping", "amendment_provenance")
    provenance = yaml.safe_load(text)[keys[0]][keys[1]][keys[2]]
    assert provenance["enforced_by"] == "validate_plan_amendment_provenance"
    assert provenance["handover_line"] == module.HANDOVER.strip()
    gaps = ("missing or wrong trailer", "plan moved to a new name", "neither permitted nor prohibited")
    assert all(gap in provenance["not_enforced"] for gap in gaps)
    owners = comment_above(text, *keys, "not_enforced")
    assert all(rec in owners for rec in ("rec-6050", "rec-6264", "rec-3360"))
