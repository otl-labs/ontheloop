"""The derived gate is a superset of read_masked (Decision 239 cl.2; rec-6276). duckdb nodes skip in the fast tier."""

from __future__ import annotations

import random
import re
import sys
from re import _compiler as compiler  # type: ignore[attr-defined]
from re import _constants as constants  # type: ignore[attr-defined]
from re import _parser as parser  # type: ignore[attr-defined]
from typing import Any

import pytest

from scripts.checks.misc import sensitive_value_corpus as corpus
from src.sensitive_values import CLASSES, PROFILES, DetectorClass, mask
from src.sensitive_values import gate as gate_module
from src.sensitive_values import profiles as profiles_module

_DUCKDB_REASON = "env: duckdb is not installed in the fast-tier venv"
_PROFILE = "read_masked"
_FRAGMENTS = (
    "AKIA ASIA AIDA AROA sk-ant- sk- ghp_ github_pat_ npg_ xoxb- AIza eyJ -----END Bearer Basic "
    "-----BEGIN PRIVATE KEY----- "  # pragma: allowlist secret
    "password passwd pwd passphrase _pass api_key client_secret access_token aws_secret_access_key sessiontoken "
    "aws_sess\u0130on_token sess\u0131ontoken aws_se\u017fsion_token aws_to\u212aen X-Amz-Sig X-Amz-S\u0131g --password "
    "= : / @ // https:// ' \" \\ assumed-role/ _information_hub [REDACTED: ] . - _ + \u0130 \u0131 \u017f \u212a \u0661 "
    "\u00a0 \x1c 0123456789 a Z 9"
).split(" ") + [" ", "\n", "\t"]


def _near_misses() -> list[str]:
    """Values one character short of or broken against each class shape, which the gate may flag but mask may leave."""
    return [case.text[:-1] for case in corpus.positives()] + [
        case.text.replace("a", "\u0130", 1) for case in corpus.positives()
    ]


def _generated(count: int) -> list[str]:
    rng = random.Random(6276)
    hexes = "ABCDEFabcdef0123456789\u0130\u0131"
    return [
        "".join(
            rng.choice(_FRAGMENTS)
            if rng.random() < 0.5
            else "".join(rng.choices(hexes, k=rng.choice((1, 4, 12, 16, 17, 24, 40, 80))))
            for _ in range(rng.randint(1, 7))
        )
        for _ in range(count)
    ]


def _single_character_nodes(tree: Any) -> Any:
    for op, value in tree:
        if op in (constants.LITERAL, constants.NOT_LITERAL, constants.IN):
            yield op, value
        elif op is constants.SUBPATTERN:
            yield from _single_character_nodes(value[3])
        elif op is constants.BRANCH:
            for branch in value[1]:
                yield from _single_character_nodes(branch)
        elif op is constants.MAX_REPEAT:
            yield from _single_character_nodes(value[2])


def _duckdb() -> Any:
    duckdb = pytest.importorskip("duckdb", reason=_DUCKDB_REASON)
    con = duckdb.connect()
    con.execute("SET threads=1")
    return con


def test_every_character_node_covers_what_python_matches() -> None:
    con = _duckdb()
    con.execute(
        "CREATE TABLE cp AS SELECT c::INT AS c, chr(c::INT) AS s FROM range(1, 1114112) t(c) "
        "WHERE c NOT BETWEEN 55296 AND 57343"
    )
    every = "".join(chr(c) for c in range(1, sys.maxunicode + 1) if not 0xD800 <= c <= 0xDFFF)
    seen: set[tuple[str, str, bool]] = set()
    missed: list[tuple[str, str, int]] = []
    for class_id in PROFILES[_PROFILE]:
        row = CLASSES[class_id]
        ignore_case = bool(row.flags & re.IGNORECASE)
        for op, value in _single_character_nodes(parser.parse(row.pattern, row.flags)):
            key = (str(op), repr(value), ignore_case)
            if key in seen:
                continue
            seen.add(key)
            tree = parser.parse("", row.flags)
            tree.data = [(op, value)]
            python = {ord(c) for c in compiler.compile(tree, tree.state.flags).findall(every)}
            rendered = gate_module._walk([(op, value)], ignore_case)
            rendered = f"(?i:{rendered})" if ignore_case else rendered
            found = con.execute("SELECT c FROM cp WHERE regexp_full_match(s, $g)", {"g": rendered}).fetchall()
            missed.extend((class_id, key[1], code) for code in sorted(python - {c for (c,) in found})[:3])
    assert len(seen) > 20
    assert missed == []


def test_gate_never_misses_a_text_the_mask_changes() -> None:
    con = _duckdb()
    planted = [case.text for case in corpus.positives()]
    texts = planted + _near_misses() + _generated(60_000)
    con.execute("CREATE TABLE x AS SELECT unnest($a) AS c, generate_subscripts($a, 1) - 1 AS i", {"a": texts})
    pattern = gate_module.superset_pattern(_PROFILE)
    flagged = {i for (i,) in con.execute("SELECT i FROM x WHERE regexp_matches(c, $g)", {"g": pattern}).fetchall()}
    changed = {i for i, text in enumerate(texts) if mask(text, _PROFILE).text != text}
    assert set(range(len(planted))) <= changed  # every planted value is one the mask acts on
    assert [texts[i] for i in sorted(changed - flagged)] == []
    assert len(flagged) < len(texts)


def test_gate_is_derived_for_every_profile_class_and_refuses_an_unknown_node(monkeypatch: pytest.MonkeyPatch) -> None:
    for profile, ids in PROFILES.items():
        pattern = gate_module.superset_pattern(profile)
        assert pattern.count("|") >= len(ids) - 1
        for class_id in ids:
            row = CLASSES[class_id]
            assert gate_module.class_pattern(row.pattern, row.flags) in pattern, class_id
    assert gate_module.class_pattern("aI[^i]", re.IGNORECASE) == "(?i:\\x{61}[\\x{49}\\x{130}\\x{131}][^\\x{69}])"
    for unknown in (r"a.b", r"a\w", r"a[\S]", r"a\D", r"(a)\1", r"(?s:a)", r"a*?", r"^a", r"(?>a)"):
        with pytest.raises(gate_module.GateError):
            gate_module.class_pattern(unknown, 0)
    with pytest.raises(gate_module.GateError):
        gate_module.class_pattern("a", re.DOTALL)
    with pytest.raises(gate_module.GateError):
        gate_module._class([(gate_module.constants.ANY, None)], False)  # no parsed class yields this
    bad = DetectorClass("BAD", "token", r"a.b", "whole", sensitivity="secret")
    monkeypatch.setitem(CLASSES, "BAD", bad)
    monkeypatch.setitem(profiles_module.PROFILES, "bad", ("BAD",))
    with pytest.raises(gate_module.GateError):
        gate_module.superset_pattern("bad")
