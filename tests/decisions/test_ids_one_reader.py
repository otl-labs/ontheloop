"""Shipping modules read a decision id through one parser (rec-6743, Decision 294 cl.7)."""

from __future__ import annotations

import re

import pytest

from scripts.checks import _common
from scripts.checks._marker_guard import make_flat_extractor, make_section_extractor
from scripts.checks.contracts import release_table
from scripts.checks.decisions.validate_tier_b_membership import (
    OWN_SPELLING,
    PARSER,
    id_patterns,
    validate_decision_id_patterns,
)
from scripts.checks.deps import validate_pre_glob_closure as pruned
from scripts.checks.verification import validate_tier_demotion_markers as demoted
from scripts.decisions.ids import DEC_ID_TEXT, dec_number

pytestmark = pytest.mark.unit


def test_shipping_modules_hold_no_decision_id_pattern(monkeypatch) -> None:
    failed: list[str] = []
    validate_decision_id_patterns(failed)
    assert failed == []

    planted = "scripts/ops_portal/decisions.py"
    source = (_common.ROOT / planted).read_text(encoding="utf-8")
    at = source.count("\n") + 1
    real = type(_common.ROOT).read_text

    def read_text(self, *args, **kwargs):
        text = real(self, *args, **kwargs)
        return text + 'X = r"dec-(\\d+)"\n' if self == _common.ROOT / planted else text

    monkeypatch.setattr(type(_common.ROOT), "read_text", read_text)
    validate_decision_id_patterns(failed)
    assert [line.split(" spells")[0] for line in failed] == [f"Decision id patterns: {planted}:{at}"]


def test_every_exempt_path_is_a_tracked_file() -> None:
    assert PARSER | OWN_SPELLING <= set(release_table.tracked_paths())


@pytest.mark.parametrize("path", sorted(OWN_SPELLING))
def test_a_module_that_keeps_its_own_spelling_keeps_the_shared_one(path: str) -> None:
    source = (_common.ROOT / path).read_text(encoding="utf-8")
    lines = id_patterns(source)
    assert lines, f"{path} spells no dec id pattern any more: take it off OWN_SPELLING"
    grouped = DEC_ID_TEXT.replace(r"\d+", r"(\d+)")
    assert [grouped in source.splitlines()[line - 1] for line in lines] == [True] * len(lines)


@pytest.mark.parametrize(
    "spelled",
    [
        r'r"dec-\d+"',
        r'"dec-\\d+"',
        r'r"^dec-0*(\d+)$"',
        r'r"dec-(\d+)"',
        r'r"dec-(?:\d+)"',
        r'r"dec-(?=\d)"',
        r'r"dec-0?[1-9]"',
        r'r"dec-[0-9]{3}"',
        r'r"dec[-:](?P<n>[0-9]+)"',
        r'r"dec\-[\d]+"',
        r'rf"#\s*{token}:\s*dec-(\d+)\s*"',
        r'rf"dec-{zeros}(\d+)"',
        r'rb"dec-(\d+)"',
        r'r"dec-0{2}\d"',
        r'r"dec-0{0,3}[1-9]"',
        r'r"dec-(?i:\d+)"',
        r'r"dec[_ -]?\d+"',
        r'r"dec(-)\d+"',
        r'r"(?:dec)-\d+"',
        r'r"[Dd]ec-\d+"',
        r'r"DEC-\d+"',
        r'r"dec-?\d+"',
        r'r"dec-{1}\d+"',
        r'r"dec-(?:0|[1-9]\d*)"',
        r'r"dec-\s*\d+"',
        r'r"dec-[+]?\d+"',
        r'r"\bdec-\d+"',
        r'r"\sdec-\d+"',
    ],
)
def test_a_dec_id_pattern_is_found(spelled: str) -> None:
    assert id_patterns(f"import re\nX = {spelled}\n") == [2]


@pytest.mark.parametrize(
    "source",
    [
        '"""A marker is dec-\\\\d+ here."""\n',
        "def f():\n    '''dec-[0-9]+'''\n",
        "x = 1  # dec-\\d+\n",
        'X = "dec-162"\n',
        'X = f"dec-{number:03d}"\n',
        'X = r"rec-\\d+"\n',
        'X = r"dec:\\d+"\n',
        'X = r"Decision (\\d+)"\n',
        'X = y.removeprefix("dec-")\n',
        'X = rf"^{DEC_ID_TEXT}$"\n',
        'X = r"codec-\\d+"\n',
    ],
)
def test_what_is_not_a_dec_id_pattern_is_left_alone(source: str) -> None:
    assert id_patterns(source) == []


def test_the_shared_spelling_stands_for_every_id_the_parser_numbers() -> None:
    for text, number in {"dec-1": 1, "dec-001": 1, "dec-0294": 294, "dec-1000": 1000}.items():
        assert re.fullmatch(DEC_ID_TEXT, text) and dec_number(text) == number
    for text in ("dec-0", "dec-000", "dec-", "dec-7x", "xdec-7", "otl-7", "dec-7\n", ""):
        assert dec_number(text) is None


@pytest.mark.parametrize(
    ("comment", "marker", "reason"),
    [
        ("# raise-approved: dec-162 why", "dec-162", "why"),
        ("# raise-approved: dec-0162 why", "dec-0162", "why"),
        ("# raise-approved: dec-0", "dec-0", None),
        ("# raise-approved: dec-000 why", "dec-000", "why"),
        ("# raise-approved: dec-162foo", "dec-162", "foo"),
        ("# raise-approved: otl-162 why", None, None),
        ("# raise-approved: rec-5 why", None, None),
        ("# raise-approved: dec:162 why", None, None),
    ],
)
def test_a_marker_reads_the_ids_it_always_read(comment: str, marker: str | None, reason: str | None) -> None:
    for extract in (make_flat_extractor("raise-approved"), make_section_extractor("budgets")):
        entry = extract(f"budgets:\n  a.py: 600  {comment}\n")["a.py"]
        assert (entry.marker, entry.reason) == (marker, reason)
    for token, on_span in (
        (pruned._PRUNED_EDGE_TOKEN, pruned._pruned_edge_marker_on_span),
        (demoted.TOKEN, demoted._marker_on_span),
    ):
        line = comment.replace("raise-approved", token)
        assert on_span([line], 1, 1) == ((marker, reason) if reason else (None, None))
