"""scripts/history_scrub/rules.py: emission, parsing, git-filter-repo 2.47.0 application, literal sources, check."""

from __future__ import annotations

import re
import stat
from pathlib import Path

import pytest

from scripts.history_scrub import rules as rl
from src.sensitive_values import DetectorClass
from tests.fixtures import rewritten_repo as rr

ACCOUNT = str(10**11 + 98765432)


def _email_class(monkeypatch: pytest.MonkeyPatch) -> None:
    row = DetectorClass(
        "FREEMAIL_ADDRESS", "identity", r"[a-z0-9.]+@freemail\.example", "whole", flags=re.IGNORECASE, sensitivity="private"
    )
    monkeypatch.setitem(rl.CLASSES, "FREEMAIL_ADDRESS", row)


def test_emitted_rules_parse_back_identically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _email_class(monkeypatch)
    rules = [rl.literal_rule(rr.TOKEN), *rl.build(["personal_email"])]
    assert rules[1].pattern.startswith(b"(?i)") and rules[1].replacement == b"[REDACTED:FREEMAIL_ADDRESS]"
    parsed = rl.parse(rl.emit(rules))
    assert [(r.category, r.pattern, r.replacement) for r in parsed] == [(r.category, r.pattern, r.replacement) for r in rules]
    target = tmp_path / "out" / "rules.txt"
    rl.write(target, rules)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert rl.read(target) == parsed


def test_apply_matches_filter_repo_semantics() -> None:
    text = b"literal:abc==>L1\r\nregex:a[b]c==>R1\n\nplain\nkeep==>split==>LAST\n"
    rules = rl.parse(text)
    assert [(r.category, r.pattern, r.replacement, r.regex is None) for r in rules] == [
        ("unknown", b"abc", b"L1", True),
        ("unknown", b"a[b]c", b"R1", False),
        ("unknown", b"plain", rl.DEFAULT_REPLACEMENT, True),
        ("unknown", b"keep==>split", b"LAST", True),
    ]
    assert rl.apply(b"abc plain keep==>split", rules) == b"L1 ***REMOVED*** LAST"
    regex_first = rl.parse(b"regex:L[0-9]==>X\nabc==>L1\n")
    assert rl.apply(b"abc", regex_first) == b"X"
    head_nul = b"\0" + b"abc" + b" " * rl.BINARY_PROBE
    late_nul = b" " * rl.BINARY_PROBE + b"\0abc"
    assert rl.apply(head_nul, rules) == head_nul
    assert rl.apply(late_nul, rules) == b" " * rl.BINARY_PROBE + b"\0L1"
    assert rl.apply(head_nul, rules, blob=False).startswith(b"\0L1")
    token = rl.literal_rule(rr.TOKEN)
    assert rl.apply(f"a{rr.TOKEN}b 9{rr.TOKEN}".encode(), [token]) == f"a{rr.MARKER}b 9{rr.TOKEN}".encode()
    with pytest.raises(rl.RulesError, match="glob"):
        rl.parse(b"glob:*.txt\n")


def test_rules_file_inside_the_repository_is_refused(tmp_path: Path) -> None:
    worktree = tmp_path / "worktree"
    rr.init(worktree)
    target = worktree / "deep" / "rules.txt"
    with pytest.raises(rl.RulesError, match="inside a git working tree"):
        rl.write(target, [rl.literal_rule(rr.TOKEN)])
    assert not target.exists()
    literals = worktree / "literals.txt"
    literals.write_text(rr.TOKEN + "\n", encoding="utf-8")
    with pytest.raises(rl.RulesError, match="inside a git working tree"):
        rl.file_literals(literals)


def test_aws_literal_comes_from_the_named_profile_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.aws_identity as identity
    import scripts.aws_profile as profiles

    asked: list[str | None] = []

    def arn(profile: str | None = None) -> str:
        asked.append(profile)
        return f"arn:aws:iam::{ACCOUNT}:user/agent-platform-session"

    monkeypatch.setattr(identity, "caller_arn", arn)
    monkeypatch.setattr(profiles, "resolve_aws_profile", lambda name: name)
    rules = rl.build(["aws_account_id"], aws_profile="named")
    assert asked == ["named"] and rules[0].matches(ACCOUNT.encode()) and not rules[0].matches(b"1" + ACCOUNT.encode())
    monkeypatch.setattr(profiles, "resolve_aws_profile", lambda name: None)
    with pytest.raises(rl.RulesError, match="default credential chain"):
        rl.build(["aws_account_id"], aws_profile="named")
    with pytest.raises(rl.RulesError, match="no literal source"):
        rl.build(["aws_account_id"])
    monkeypatch.setattr(profiles, "resolve_aws_profile", lambda name: name)
    monkeypatch.setattr(identity, "caller_arn", lambda profile=None: "arn:aws:iam::not-an-account:user/x")
    with pytest.raises(rl.RulesError, match="no account id"):
        rl.aws_literals("named")

    def broken(profile: str | None = None) -> str:
        raise RuntimeError(f"denied for {ACCOUNT}")

    monkeypatch.setattr(identity, "caller_arn", broken)
    with pytest.raises(rl.RulesError) as raised:
        rl.aws_literals("named")
    assert str(raised.value) == "caller-arn failed for profile 'named': RuntimeError"
    literals = tmp_path / "literals.txt"
    literals.write_text(f"# extra accounts\n{rr.TOKEN}\n\n{rr.TOKEN}\n", encoding="utf-8")
    assert len(rl.build(["aws_account_id"], literals_file=literals)) == 1
    with pytest.raises(rl.RulesError, match="twelve digits"):
        rl.literal_rule("12345")
    with pytest.raises(rl.RulesError, match="unknown category"):
        rl.build(["nothing"])


def test_check_reports_category_and_file_never_the_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rules_path = tmp_path / "rules.txt"
    rl.write(rules_path, [rl.literal_rule(rr.TOKEN)])
    leaky, clean = tmp_path / "leaky.out", tmp_path / "clean.out"
    leaky.write_text(f"value {rr.TOKEN}\n", encoding="utf-8")
    clean.write_text("nothing here\n", encoding="utf-8")
    assert rl.main(["check", "--rules", str(rules_path), str(leaky), str(clean)]) == 1
    out = capsys.readouterr().out
    assert out.splitlines() == [f"LEAK category=aws_account_id file={leaky}", f"NO_MATCH file={clean}"]
    assert rr.TOKEN not in out
    assert rl.main(["check", "--rules", str(rules_path), str(clean)]) == 0
    assert rl.main(["check", "--rules", str(tmp_path / "absent.txt"), str(clean)]) == 2
    assert "RULES ERROR RulesError" in capsys.readouterr().err


def test_class_rules_need_a_defined_class_and_emit_refuses_a_multiline_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(rl.CLASSES, "NEON_ORG_ID", raising=False)
    with pytest.raises(rl.RulesError, match="NEON_ORG_ID is undefined"):
        rl.build(["neon_org_id"])
    row = DetectorClass("NEON_ORG_ID", "identity", r"org-[a-z]+-[0-9]+", "whole", sensitivity="private")
    monkeypatch.setitem(rl.CLASSES, "NEON_ORG_ID", row)
    assert rl.class_rule("neon_org_id").pattern == b"org-[a-z]+-[0-9]+"
    with pytest.raises(rl.RulesError, match="one-line regex"):
        rl.emit([rl.Rule("aws_account_id", b"a\nb", rl.marker("aws_account_id"), re.compile(b"a\nb"))])
    with pytest.raises(rl.RulesError, match="one-line regex"):
        rl.emit(rl.parse(b"plain\n"))
