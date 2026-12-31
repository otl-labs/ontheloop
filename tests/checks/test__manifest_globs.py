"""Mirror test for scripts/checks/_manifest_globs.py: one AST reading of a manifest Entry's tier fields."""

from __future__ import annotations

import ast
from typing import cast

from scripts.checks import _manifest_globs as mg
from scripts.checks import registry
from scripts.paths import role_rel

_IMPORT = "from scripts.checks._schema import Entry, CORE\n"
_SCHEMA = 'CORE = ("a/**", "b/**")\nOTHER = ("c/**",)\n'


def _view(source: str) -> mg.View:
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Entry")
    value = next((kw.value for kw in call.keywords if kw.arg == "pre_globs"), None)
    return mg.pre_globs_view(value, mg.schema_bindings(tree))


def _call(source: str) -> tuple[ast.Call, mg.Bindings]:
    tree = ast.parse(source)
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Entry")
    return call, mg.schema_bindings(tree)


def _entry(globs: str, imports: str = _IMPORT) -> str:
    return f'{imports}E = Entry(name="n", module="m", attr="a", pre_globs={globs})\n'


def test_schema_glob_tuples_keeps_single_binding_string_tuples() -> None:
    assert mg.schema_glob_tuples(_SCHEMA) == {"CORE": ("a/**", "b/**"), "OTHER": ("c/**",)}
    assert mg.schema_glob_tuples('X: tuple = ("a",)\n') == {"X": ("a",)}
    assert mg.schema_glob_tuples('X = ("a",)\nX = ("b",)\n') == {}
    assert mg.schema_glob_tuples('X = ("a",)\nX += ("b",)\n') == {}
    assert mg.schema_glob_tuples('X = ("a", 1)\n') == {}
    assert mg.schema_glob_tuples('X = ["a"]\n') == {}
    assert mg.schema_glob_tuples('X = ("a",)\ndef f():\n    global X\n    X = ("b",)\n') == {}
    assert mg.schema_glob_tuples('from y import *\nX = ("a",)\n') == {}
    assert mg.schema_glob_tuples("def broken(:\n") == {}
    assert mg.schema_glob_tuples("X = 1\x00\n") == {}


def test_proven_splats_resolve() -> None:
    tuples = mg.schema_glob_tuples(_SCHEMA)
    bare = _view(_entry('("x/**", *CORE)'))
    assert bare == ("x/**", mg.Splat("CORE"))
    assert mg.resolve(bare, tuples) == ("x/**", "a/**", "b/**")
    attr = _view(_entry("(*_schema.OTHER,)", "from scripts.checks._schema import Entry\nfrom scripts.checks import _schema\n"))
    assert mg.resolve(attr, tuples) == ("c/**",)
    assert _view(_entry("None")) is None
    assert _view("E = Entry(name='n')\n") is None


def test_unproven_splats_are_unresolvable() -> None:
    forms = {
        "shadow": _entry("(*CORE,)", "from scripts.checks._schema import Entry\nCORE = ('z',)\n"),
        "other module": _entry("(*CORE,)", "from scripts.checks._schema import Entry\nfrom other import CORE\n"),
        "aliased": _entry("(*CORE,)", "from scripts.checks._schema import Entry, CORE as CORE2\n"),
        "relative": _entry("(*CORE,)", "from scripts.checks._schema import Entry\nfrom .x import CORE\n"),
        "other attr base": _entry("(*other.CORE,)", "from scripts.checks._schema import Entry\nimport other\n"),
        "rebound": _entry("(*CORE,)", _IMPORT + "CORE = ('z',)\n"),
        "nested for": _entry("(*CORE,)", _IMPORT + "for CORE in ():\n    pass\n"),
        "nested def": _entry("(*CORE,)", _IMPORT + "def f():\n    global CORE\n"),
        "nested with": _entry("(*CORE,)", _IMPORT + "with x as CORE:\n    pass\n"),
        "nested except": _entry("(*CORE,)", _IMPORT + "try:\n    pass\nexcept E as CORE:\n    pass\n"),
        "nested if": _entry("(*CORE,)", _IMPORT + "if x:\n    CORE = 1\n"),
        "function arg": _entry("(*CORE,)", _IMPORT + "def f(CORE):\n    pass\n"),
        "match capture": _entry("(*CORE,)", _IMPORT + "match x:\n    case [1, *CORE]:\n        pass\n"),
        "match as": _entry("(*CORE,)", _IMPORT + "match x:\n    case 1 as CORE:\n        pass\n"),
        "match rest": _entry("(*CORE,)", _IMPORT + "match x:\n    case {1: 2, **CORE}:\n        pass\n"),
        "star import": _entry("(*CORE,)", _IMPORT + "from y import *\n"),
        "nested import": _entry(
            "(*CORE,)", "from scripts.checks._schema import Entry\nif x:\n    from scripts.checks._schema import CORE\n"
        ),
        "attribute stored": _entry(
            "(*_schema.OTHER,)",
            "from scripts.checks._schema import Entry\nfrom scripts.checks import _schema\n_schema.OTHER = ('z',)\n",
        ),
        "aliased module": _entry(
            "(*s.OTHER,)", "from scripts.checks._schema import Entry\nfrom scripts.checks import _schema as s\n"
        ),
    }
    for label, source in forms.items():
        assert isinstance(_view(source), mg.Unresolvable), label


_MODULE_IMPORT = "from scripts.checks._schema import Entry\nfrom scripts.checks import _schema\n"


def test_setattr_on_schema_unproves_splat() -> None:
    """Code that can rewrite a shared tuple unproves both splat forms, whatever names it goes through."""
    writes = {
        "setattr": "setattr(_schema, 'CORE', ('z',))\n",
        "delattr": "delattr(_schema, 'CORE')\n",
        "vars": "vars(_schema).update(CORE=('z',))\n",
        "dunder dict": "_schema.__dict__['CORE'] = ('z',)\n",
        "attribute store": "_schema.CORE = ('z',)\n",
        "globals": "globals()['CORE'] = ('z',)\n",
        "alias": "s = _schema\ns.CORE = ('z',)\n",
        "sys.modules": "import sys\nsys.modules['scripts.checks._schema'].CORE = ('z',)\n",
        "comprehension target": "X = [0 for _schema.__dict__['CORE'] in (('z',),)]\n",
        "annotation": "X: setattr(_schema, 'CORE', ('z',)) = 1\n",
    }
    assert not isinstance(_view(_entry("(*_schema.CORE,)", _MODULE_IMPORT)), mg.Unresolvable)
    for label, write in writes.items():
        bare = f"from scripts.checks import _schema\n{write}{_IMPORT}"
        assert isinstance(_view(_entry("(*CORE,)", bare)), mg.Unresolvable), label
        assert isinstance(_view(_entry("(*_schema.CORE,)", _MODULE_IMPORT + write)), mg.Unresolvable), label
    for globs in ("(*CORE,)", "(*_schema.CORE,)"):
        inside = _entry(globs, "from scripts.checks import _schema\n" + _IMPORT)
        assert not isinstance(_view(inside), mg.Unresolvable), globs
        inside = inside.replace('name="n"', """name="n", owner=setattr(_schema, 'CORE', ('z',))""")
        assert isinstance(_view(inside), mg.Unresolvable), globs


def test_type_parameter_shadow_is_unresolvable() -> None:
    for shadow in ("def f[CORE](): ...\n", "class C[CORE]: ...\n", "type T[CORE] = CORE\n"):
        assert isinstance(_view(_entry("(*CORE,)", _IMPORT + shadow)), mg.Unresolvable), shadow


def test_manifest_shape_violations_name_each_breach() -> None:
    def shape(source: str) -> str:
        return " | ".join(mg.manifest_shape_violations(ast.parse(source)))

    head = '"""Doc."""\n\nfrom __future__ import annotations\n\n' + _IMPORT
    entries = 'ENTRIES: tuple[Entry, ...] = (Entry(name="a", pre_globs=(*CORE, "x")), Entry(name="b"))\n'
    assert shape(head + entries) == ""
    assert shape(_MODULE_IMPORT + 'ENTRIES = (_schema.Entry(name="a"),)\n') == ""
    for label, source in {
        "call": head + "print(1)\n" + entries,
        "other import": head + "import os\n" + entries,
        "aliased import": head + "from scripts.checks._schema import OTHER as O\n" + entries,
        "sibling module import": head + "from scripts.checks import registry\n" + entries,
        "condition": head + "if CORE:\n    pass\n" + entries,
        "call in an entry": head + 'ENTRIES = (Entry(name="a".upper()),)\n',
        "call in a field no other rule reads": head + 'ENTRIES = (Entry(name="a", owner=print(1)),)\n',
        "operator in such a field": head + 'ENTRIES = (Entry(name="a", owner=CORE or "x"),)\n',
    }.items():
        assert "code beyond" in shape(source), label
    assert "line 6: code beyond" in shape(head + "print(1)\n" + entries)
    for label, source in {
        "an empty or unparseable file": "",
        "no tuple": head,
        "a slice drops entries": head + entries.rstrip() + "[:1]\n",
        "rebound": head + entries + "ENTRIES = ()\n",
        "another value": head + "X = 1\n" + entries,
        "a list": head + 'ENTRIES = [Entry(name="a")]\n',
        "another name": head + 'OTHER = (Entry(name="a"),)\n',
    }.items():
        assert "single ENTRIES tuple" in shape(source), label
    for label, source in {
        "an entry inside an entry": head + 'ENTRIES = (Entry(name="a", module=Entry(name="b")),)\n',
        "an entry outside the tuple": head + entries + 'Entry(name="c")\n',
        "an element that is no entry": head + "ENTRIES = (CORE,)\n",
    }.items():
        assert "not the same set" in shape(source), label


def test_unstarred_name_element_is_unresolvable() -> None:
    assert isinstance(_view(_entry("(CORE,)")), mg.Unresolvable)
    assert isinstance(_view(_entry("(_schema.OTHER,)", "from scripts.checks import _schema\nEntry = 1\n")), mg.Unresolvable)


def test_non_literal_whole_value_is_unresolvable() -> None:
    for value in ("CORE", "_schema.OTHER", "f()", '["a"]', '("a",) + ("b",)', '("a/**")', "(1,)"):
        assert isinstance(_view(_entry(value)), mg.Unresolvable), value


def test_resolve_unknown_name_is_unresolvable() -> None:
    assert isinstance(mg.resolve((mg.Splat("MISSING"),), {}), mg.Unresolvable)
    assert mg.resolve(None, {}) is None
    unresolvable = mg.Unresolvable("x")
    assert mg.resolve(unresolvable, {}) is unresolvable


_TO_GLOB = registry.expander(role_rel)


def test_role_token_resolves_to_role_path() -> None:
    """The live registry: a role: pattern reaches the fast tier as the role's own path, never as the token."""
    tokens = [g for e in registry._ALL_ENTRIES.values() for g in e.pre_globs or () if registry.role_name(g) is not None]
    assert "role:decisions" in tokens and "role:plans/**" in tokens
    assert mg.resolve(("role:decisions", "role:plans/**"), {}, _TO_GLOB) == (
        role_rel("decisions"),
        role_rel("plans") + "**",
    )
    steps = [glob for step in registry.pre_sequence() for glob in step.pre_globs or ()]
    assert {role_rel("decisions"), role_rel("plans") + "**"} <= set(steps)
    assert not [glob for glob in steps if registry.role_name(glob) is not None]


def test_role_pattern_without_a_path_is_unresolvable() -> None:
    assert "no role table" in cast(mg.Unresolvable, mg.resolve(("role:decisions",), {})).reason
    assert mg.resolve(("a/**",), {}) == ("a/**",)
    assert "nowhere" in cast(mg.Unresolvable, mg.resolve(("a/**", "role:nowhere"), {}, _TO_GLOB)).reason
    assert mg.resolve((mg.Splat("CORE"),), {"CORE": ("role:decisions",)}, _TO_GLOB) == (role_rel("decisions"),)


def test_tier_field_violations_names_each_field() -> None:
    def violations(source: str, tuples: dict[str, tuple[str, ...]] | None = None) -> str:
        call, bindings = _call(source)
        return " | ".join(mg.tier_field_violations(call, bindings, tuples or {}))

    ok = 'Entry(name="n", module="m", attr="a", pre=True, product_coupled=False, full_segment=None, pre_globs=("a",))'
    assert violations(ok) == ""
    assert violations('Entry(name="n", module="m", attr="a", full_segment="full_after_lint")') == ""
    assert "positional" in violations('Entry("n", module="m")')
    assert "`**`" in violations('Entry(name="n", **{"pre_globs": ()})')
    assert "`name=`" in violations("Entry(name=N, module='m')")
    assert "`name=`" in violations("Entry(module='m')")
    assert "`full_segment=`" in violations('Entry(name="n", full_segment=F)')
    assert "`pre=`" in violations('Entry(name="n", pre=P)')
    assert "`product_coupled=`" in violations('Entry(name="n", product_coupled=1)')
    assert "`pre_globs=`" in violations(_entry("f()"))
    assert "unknown" in violations(_entry("(*CORE,)"), {})
    assert violations(_entry("(*CORE,)"), mg.schema_glob_tuples(_SCHEMA)) == ""


def test_runtime_entries_match_ast_view() -> None:
    """Head text may execute here; static-invisible rewriting shows as a runtime/AST disagreement."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    tuples = mg.schema_glob_tuples((root / "scripts/checks/_schema.py").read_text(encoding="utf-8"))
    ast_entries: dict[str, tuple[bool, str | None, tuple[str, ...] | None]] = {}
    for manifest in sorted((root / "scripts/checks").glob("*/_manifest.py")):
        tree = ast.parse(manifest.read_text(encoding="utf-8"))
        bindings = mg.schema_bindings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "Entry":
                kw = {k.arg: k.value for k in node.keywords}
                globs = mg.resolve(mg.pre_globs_view(kw.get("pre_globs"), bindings), tuples, _TO_GLOB)
                assert not isinstance(globs, mg.Unresolvable), manifest
                pre = isinstance(kw.get("pre"), ast.Constant) and bool(kw["pre"].value)
                seg = kw["full_segment"].value if isinstance(kw.get("full_segment"), ast.Constant) else None
                ast_entries[ast.literal_eval(kw["name"])] = (pre, seg, globs)
    runtime = {e.name: (e.pre, e.full_segment, registry.entry_globs(e)) for e in registry._ALL_ENTRIES.values()}
    assert runtime == ast_entries
