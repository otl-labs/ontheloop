"""parse_yaml parses each text once per process and never shares a value between callers (rec-7734)."""

from __future__ import annotations

import pytest
import yaml

from scripts import contract_rules as cr

_DOC = "a:\n  - 1\n  - {b: 2}\n"


@pytest.fixture
def loads(monkeypatch):
    """Loader constructions, counted at the loader classes so a yaml.load bound early is still seen."""
    made: list[type] = []
    for cls in {yaml.reader.Reader, getattr(yaml, "CSafeLoader", yaml.SafeLoader)}:

        def counted(self, *args, _init=cls.__init__, _cls=cls, **kwargs):
            made.append(_cls)
            _init(self, *args, **kwargs)

        monkeypatch.setattr(cls, "__init__", counted)
    cr.clear_parse_memory()
    yield made
    cr.clear_parse_memory()


class TestParseOnce:
    def test_a_text_parsed_twice_reaches_the_loader_once(self, loads):
        assert cr.parse_yaml(_DOC) == cr.parse_yaml(_DOC) == {"a": [1, {"b": 2}]}
        assert len(loads) == 1

    def test_no_callers_change_is_seen_by_the_next(self, loads):
        first = cr.parse_yaml(_DOC)
        first["a"].append("first")
        later = cr.parse_yaml(_DOC)
        assert later == {"a": [1, {"b": 2}]}
        later["a"][1]["b"] = "later"
        assert cr.parse_yaml(_DOC) == {"a": [1, {"b": 2}]}
        assert len(loads) == 1

    def test_shared_anchors_stay_shared_inside_one_value(self, loads):
        text = "x: &n [1]\ny: *n\n"
        cr.parse_yaml(text)
        value = cr.parse_yaml(text)
        assert value["x"] is value["y"]

    def test_a_value_too_deep_to_copy_is_still_returned(self, loads):
        text = "[" * 900 + "]" * 900
        for _ in range(2):
            value = cr.parse_yaml(text)
            depth = 0
            while value:
                value, depth = value[0], depth + 1
            assert depth == 899

    def test_a_swapped_loader_parses_again(self, loads, monkeypatch):
        cr.parse_yaml(_DOC)
        monkeypatch.setattr(cr, "_SAFE_LOADER", yaml.SafeLoader)
        assert cr.parse_yaml(_DOC) == {"a": [1, {"b": 2}]}
        assert len(loads) == 2

    def test_a_text_that_does_not_parse_raises_each_time(self, loads):
        for _ in range(2):
            with pytest.raises(yaml.YAMLError):
                cr.parse_yaml("a: [")
        assert len(loads) == 2

    def test_only_a_str_is_remembered(self, loads):
        assert cr.parse_yaml(b"a: 1") == cr.parse_yaml(b"a: 1") == {"a": 1}
        assert len(loads) == 2

    def test_the_bound_drops_the_oldest_text(self, loads, monkeypatch):
        monkeypatch.setattr(cr, "_PARSE_MEMORY_MAX", 2)
        for text in ("a: 1", "b: 2", "c: 3"):
            cr.parse_yaml(text)
        cr.parse_yaml("c: 3")
        cr.parse_yaml("b: 2")
        assert len(loads) == 3
        cr.parse_yaml("a: 1")
        assert len(loads) == 4

    def test_the_bound_is_8192_texts(self):
        assert cr._PARSE_MEMORY_MAX == 8192

    def test_clearing_empties_the_memory(self, loads):
        cr.parse_yaml(_DOC)
        cr.clear_parse_memory()
        cr.parse_yaml(_DOC)
        assert len(loads) == 2

    def test_switched_off_every_call_reaches_the_loader(self, loads, monkeypatch):
        cr.parse_yaml(_DOC)
        monkeypatch.setattr(cr, "PARSE_MEMORY_ON", False)
        cr.parse_yaml(_DOC)
        cr.parse_yaml(_DOC)
        assert len(loads) == 3
