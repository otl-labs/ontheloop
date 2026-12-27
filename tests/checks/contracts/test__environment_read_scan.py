"""The scanner behind validate_environment_reads (rec-6725): what counts as a read, and how a name resolves."""

from __future__ import annotations

import pytest

from scripts.checks.contracts._environment_read_scan import scan

LIB = "NAME = 'FROM_LIB'\nONE, TWO = 'FIRST', 'SECOND'\ndef take(env):\n    return env['TAKEN']\n"
LIB += """
TWICE = 'FIRST_VALUE'
if ONE:
    TWICE = input()
SET_LATER = 'FIRST_VALUE'
def set_later():
    global SET_LATER
    SET_LATER = input()
REPLACED = 'FIRST_VALUE'
from src.other import REPLACED
KEPT = 'KEPT_VALUE'
class Holder:
    KEPT = 'NOT_THE_CONSTANT'
def local():
    KEPT = 'NOT_THE_CONSTANT'
pick = lambda: (KEPT := 'NOT_THE_CONSTANT')
"""


def _scan(body: str) -> tuple[set[str], set[str]]:
    out, findings = scan({"src/lib.py": LIB, "src/a.py": body})
    assert findings == []
    reads = out.get("src/a.py")
    return (set(reads.names), set(reads.computed)) if reads else (set(), set())


@pytest.mark.parametrize(
    ("body", "name"),
    [
        ("import os\nos.environ.get('X')", "X"),
        ("import os\nos.environ.setdefault('X', '1')", "X"),
        ("import os\nos.environ['X']", "X"),
        ("import os\nos.environ['X'] += 'a'", "X"),
        ("import os\nsaved = os.environ.pop('X', None)", "X"),
        ("import os\nread = os.environ.get\nread('X')", "X"),
        ("import os\nchild = {**os.environ, 'Y': '1'}\nchild['X']", "X"),
        ("import os\ndef f(env):\n    return env['X']\nf(os.environ)", "X"),
        ("import os\n'X' in os.environ", "X"),
        ("import os\nos.getenv('X')", "X"),
        ("import os as _os\n_os.environ.get('X')", "X"),
        ("from os import environ\nenviron.get('X')", "X"),
        ("from os import getenv as g\ng('X')", "X"),
        ("import os\nK = 'X'\nos.environ.get(K)", "X"),
        ("import os\nJ, K = 'W', 'X'\nos.environ.get(K)", "X"),
        ("import os\nfrom src.lib import NAME\nos.environ.get(NAME)", "FROM_LIB"),
        ("import os\nfrom src import lib\nos.environ.get(lib.TWO)", "SECOND"),
        ("import os\nbase = dict(os.environ)\nbase.get('X')", "X"),
        ("import os\ndef f(given=None):\n    e = given or os.environ\n    return e['X']", "X"),
        ("def f(env):\n    return env.get('X')", "X"),
        ("import os\ndef f(root, given=os.environ):\n    return given.get('X')", "X"),
        ("import os\ndef f(*, given=os.environ):\n    return given['X']", "X"),
        ("class C:\n    def f(self):\n        return self._env['X']", "X"),
        ("import os\ndef f(flag):\n    given = os.environ if flag else {}\n    return given['X']", "X"),
    ],
)
def test_a_read_resolves_its_name(body: str, name: str) -> None:
    assert _scan(body) == ({name}, set())


@pytest.mark.parametrize(
    "body",
    [
        "import os\nos.environ['X'] = '1'",
        "import os\ndel os.environ['X']",
        "import os\nos.environ.pop('X', None)",
        "import os\nchild = {**os.environ, 'X': '1'}",
        "def f(env):\n    return env.get('lower')",
        "import os\nos.environ.update(X='1')",
        "import os\ndef f():\n    return dict(os.environ)",
        "import os, subprocess\nsubprocess.run(['x'], env=os.environ)",
        "import os\ndef f():\n    given = os.environ\ndef g(given):\n    return given.get('X')",
        "def f(settings):\n    return settings.get('X')",
        "import os\nfrom src import lib\nlib.take(os.environ)",
    ],
)
def test_a_write_a_copy_or_another_mapping_is_no_read(body: str) -> None:
    assert _scan(body) == (set(), set())


@pytest.mark.parametrize(
    ("body", "site"),
    [
        ("import os\ndef f(key):\n    return os.environ.get(key)", "f"),
        ("import os\nclass C:\n    def f(self):\n        return [k for k in os.environ if k]", "C.f"),
        ("import os\nfor k, v in os.environ.items():\n    print(k)", "<module>"),
        ("import os\ndef f(given):\n    return given['X']\ndef g():\n    return f(os.environ)", "g"),
        ("import os\ndef g(call):\n    return call(given=os.environ)", "g"),
        ("import os\ndef g(call):\n    return call(*os.environ)", "g"),
        ("import os\ndef g():\n    return map(os.environ.get, NAMES)", "g"),
        ("import os\ndef g():\n    return os.environ | {}", "g"),
        ("def f(env):\n    return {k for k in env}", "f"),
        ("def f(env):\n    return [v for _, v in env.items()]", "f"),
        ("def f(env, key):\n    return env.get(key)", "f"),
        ("from src.gone import MISSING\ndef f(env):\n    return env.get(MISSING)", "f"),
        ("def f(env, part):\n    return env.get(f'{part}_X')", "f"),
        ("import os\ndef g(calls):\n    return calls[0](os.environ)", "g"),
        ("import os\ndef f():\n    global E\n    E = os.environ", "f"),
        ("import os\nclass C:\n    e = os.environ", "C"),
        ("import os\ndef g():\n    return {'e': os.environ}", "g"),
        ("import os\nclass C:\n    def f(self):\n        self.lookup = os.environ.get", "C.f"),
        ("import os\ndef show(env):\n    return 1\ndef g(m):\n    return m.show(os.environ)", "g"),
        ("import os\nK = 'X'\ndef f(K):\n    return os.environ.get(K)", "f"),
        ("import os\nK = 'X'\ndef f(names):\n    for K in names:\n        os.environ.get(K)", "f"),
        ("import os\nK = 'X'\nK = input()\nos.environ.get(K)", "<module>"),
        ("import os\nfrom src.lib import NAME\nNAME = input()\nos.environ.get(NAME)", "<module>"),
        ("import os\nK = 'X'\ndef set_k():\n    global K\n    K = input()\nos.environ.get(K)", "<module>"),
        (
            (
                "import os\ndef f(x):\n    return x['ZZ']\nclass D:\n    def f(self, env):\n        return 1\n"
                "def g():\n    return f(os.environ)"
            ),
            "g",
        ),
    ],
)
def test_a_name_that_does_not_resolve_is_a_computed_read(body: str, site: str) -> None:
    assert _scan(body) == (set(), {site})


@pytest.mark.parametrize(
    ("body", "reads"),
    [
        ("import os\ng = os.getenv\ng('X')", ({"X"}, set())),
        ("import os\ndef f(get=os.getenv):\n    return get('X')", ({"X"}, set())),
        ("from os import getenv\ng = getenv\ng('X')", ({"X"}, set())),
        ("import os\ndef f(names):\n    return map(os.getenv, names)", (set(), {"f"})),
        ("from os import getenv\ndef f(names):\n    return map(getenv, names)", (set(), {"f"})),
        ("import os\nclass C:\n    def f(self):\n        self.get = os.getenv", (set(), {"C.f"})),
        ("import os\nif True:\n    g = os.getenv\nh = g\nh('X')", ({"X"}, set())),
        ("import os\nif True:\n    g = os.environ.get\ndef f(get=g):\n    return get('X')", ({"X"}, set())),
        ("def f(env):\n    get = env.get\n    return get('X')", ({"X"}, set())),
        ("import os\n(g := os.getenv)('X')", ({"X"}, set())),
        ("import os\ndef f(names):\n    return map((g := os.getenv), names)", (set(), {"f"})),
    ],
)
def test_an_aliased_getenv_is_never_silent(body: str, reads: tuple[set[str], set[str]]) -> None:
    assert _scan(body) == reads


@pytest.mark.parametrize(
    ("body", "reads"),
    [
        ("import os\nif True:\n    a = os.environ\nb = a\nb['X']", ({"X"}, set())),
        ("import os\nif True:\n    if True:\n        a = os.environ\n    b = a\nc = b\nc['X']", ({"X"}, set())),
        ("import os\nif True:\n    a = os.environ\nb = a\ndef f(key):\n    return b[key]", (set(), {"f"})),
        ("import os\n(a := os.environ)['X']", ({"X"}, set())),
        ("import os\nfrom src.lib import TWICE\nos.environ.get(TWICE)", (set(), {"<module>"})),
        ("import os\nfrom src import lib\nos.environ.get(lib.TWICE)", (set(), {"<module>"})),
        ("import os\nfrom src.lib import SET_LATER\nos.environ.get(SET_LATER)", (set(), {"<module>"})),
        ("import os\nfrom src.lib import REPLACED\nos.environ.get(REPLACED)", (set(), {"<module>"})),
        ("import os\nfrom src.lib import KEPT\nos.environ.get(KEPT)", ({"KEPT_VALUE"}, set())),
    ],
)
def test_second_hop_aliases_and_rebound_imports_are_seen(body: str, reads: tuple[set[str], set[str]]) -> None:
    assert _scan(body) == reads


def test_a_file_that_does_not_parse_is_a_finding_only_when_it_names_the_environment() -> None:
    assert scan({"src/a.py": "def (:"}) == ({}, [])
    _out, findings = scan({"src/a.py": "import os\nos.environ.get('X'\n"})
    assert findings == ["src/a.py names the environment and does not parse, so its reads are unknown"]
