"""The literal test may only skip a pattern that could not have changed the text (rec-6638)."""

from __future__ import annotations

import random
import re
import string
import sys

import pytest

from scripts.checks.misc import sensitive_value_corpus as corpus
from src.sensitive_values import CLASSES, PROFILES, MaskResult, engine, mask
from src.sensitive_values.classes import DetectorClass
from src.sensitive_values.literals import fold, required_literals

NO_LITERAL = {"ACCOUNT_ID"}


def _every_pattern(text: str, profile: str) -> MaskResult:
    """mask() with no literal test: every pattern runs on every pass."""
    counts = dict.fromkeys(PROFILES[profile], 0)
    for _ in range(engine.MAX_PASSES):
        before = sum(counts.values())
        for class_id in PROFILES[profile]:
            row = CLASSES[class_id]
            text = row.regex.sub(engine._replacer(row, counts), text)
        if sum(counts.values()) == before:
            break
    return MaskResult(text, {k: v for k, v in counts.items() if v})


def _atoms() -> list[str]:
    atoms = ["[REDACTED:", "]", ":", "=", ' "', "'", "\\", "@", " ", "\n", "1" * 12, "A1b2" * 9, "x7Q" * 12, "g", "\u00e9"]
    for row in CLASSES.values():
        for literal in required_literals(row.pattern, row.flags) or ():
            odd = literal.replace("s", "\u017f").replace("k", "\u212a").replace("i", "\u0130")
            atoms += [literal, literal.upper(), literal[:-1], odd]
    return atoms


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_skipping_a_pattern_never_changes_the_masked_text(profile: str) -> None:
    cases = [case.text for case in corpus.all_cases()]
    texts = list(cases)
    rng, atoms = random.Random(6638), _atoms()
    texts += ["".join(rng.choice(atoms) for _ in range(rng.randint(1, 14))) for _ in range(8000)]
    texts += ["".join(rng.choices(cases, k=3)) for _ in range(500)]
    expected = [_every_pattern(text, profile) for text in texts]
    assert sum(bool(result.counts) for result in expected) > 300
    assert [mask(text, profile) for text in texts] == expected


def test_only_the_account_id_has_no_literal() -> None:
    assert {cid for cid, row in CLASSES.items() if required_literals(row.pattern, row.flags) is None} == NO_LITERAL


def test_fold_covers_every_character_the_patterns_fold() -> None:
    every = "".join(chr(code) for code in range(sys.maxunicode + 1) if not 0xD800 <= code <= 0xDFFF)
    for letter in string.ascii_lowercase:
        assert {fold(char) for char in re.findall(letter, every, re.IGNORECASE)} == {letter}


@pytest.mark.parametrize(
    "pattern", [r"(?:secret|\d{4})x", r"(?:token)?=", r"ab", r"[^a]+", r"(?i:key)=", r"(?>abcd)", r"(?i)secret"]
)
def test_a_pattern_with_no_sure_literal_is_always_run(pattern: str) -> None:
    assert required_literals(pattern, 0) is None
    assert required_literals("secret", re.DOTALL) is None


def test_a_changed_pattern_masks_the_next_call(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "new-shape-12345 beside older text"
    assert mask(text, "read_masked").counts == {}
    row = DetectorClass("ANTHROPIC_API_KEY", "token", r"new-shape-\d+", "whole", sensitivity="secret")
    monkeypatch.setitem(CLASSES, "ANTHROPIC_API_KEY", row)
    assert mask(text, "read_masked") == MaskResult("[REDACTED:ANTHROPIC_API_KEY] beside older text", {"ANTHROPIC_API_KEY": 1})


def test_plain_text_runs_only_the_pattern_without_a_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    class _Spy:
        def __init__(self, class_id: str, regex: re.Pattern[str]) -> None:
            self.class_id, self.regex = class_id, regex

        def sub(self, repl: object, text: str) -> str:
            ran.append(self.class_id)
            return self.regex.sub(repl, text)  # type: ignore[call-overload]

    for class_id, row in list(CLASSES.items()):
        spied = DetectorClass(row.id, row.family, row.pattern, row.kind, row.accept, row.flags, sensitivity=row.sensitivity)
        object.__setattr__(spied, "regex", _Spy(class_id, row.regex))
        monkeypatch.setitem(CLASSES, class_id, spied)
    mask("Read the file, then ran the tests: 12 passed.", "read_masked")
    assert set(ran) == NO_LITERAL


def test_a_marker_is_searched_by_the_patterns_after_it(monkeypatch: pytest.MonkeyPatch) -> None:
    first = DetectorClass("BEARER_TOKEN", "token", "hide-me", "whole", flags=re.IGNORECASE, sensitivity="secret")
    second = DetectorClass("GITHUB_TOKEN", "token", "bearer_token", "whole", flags=re.IGNORECASE, sensitivity="secret")
    monkeypatch.setitem(CLASSES, "BEARER_TOKEN", first)
    monkeypatch.setitem(CLASSES, "GITHUB_TOKEN", second)
    monkeypatch.setitem(PROFILES, "write_time", ("BEARER_TOKEN", "GITHUB_TOKEN"))
    assert mask("Hide-Me", "write_time") == _every_pattern("Hide-Me", "write_time")
    assert mask("Hide-Me", "write_time").counts == {"BEARER_TOKEN": 1, "GITHUB_TOKEN": 1}
