"""What counts as evidence on main: a quote of code on its line, and every file that still names a subject."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.closing_list import evidence

PY = '''"""def documented_only(): pass"""
def real_function(value):  # comment_only_words here
    """inner docstring words"""
    return value + 1
'''


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for rel, text in {
        "pkg/mod.py": PY,
        "pkg/broken.py": "def (:\n    real_enough_text = 1\n",
        "conf/a.yaml": "# setting_in_comment: 1\nreal_setting: 5 # trailing_words_here\n",
        "docs/plans/PLAN-x.yaml": "real_setting: 5 and more\n",
        "notes.md": "real_setting is described here\n",
    }.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    (tmp_path / "link.py").symlink_to(tmp_path / "pkg/mod.py")
    (tmp_path / "bytes.bin").write_bytes(b"\xff\xfe real_setting")
    return tmp_path


@pytest.mark.parametrize(
    ("rel", "line", "quote", "found"),
    [
        ("pkg/mod.py", 2, "def real_function(value):", True),
        ("pkg/mod.py", 4, "def   real_function(value):", True),
        ("pkg/mod.py", 9, "def real_function(value):", False),
        ("pkg/mod.py", 1, "def documented_only(): pass", False),
        ("pkg/mod.py", 2, "comment_only_words here", False),
        ("pkg/mod.py", 3, "inner docstring words", False),
        ("pkg/mod.py", 4, "return", False),
        ("pkg/broken.py", 2, "real_enough_text = 1", False),
        ("conf/a.yaml", -10, "real_setting: 5", False),
        ("conf/a.yaml", 2, "real_setting: 5", True),
        ("conf/a.yaml", 1, "setting_in_comment: 1", False),
        ("conf/a.yaml", 2, "trailing_words_here", False),
        ("docs/plans/PLAN-x.yaml", 1, "real_setting: 5 and more", False),
        ("link.py", 2, "def real_function(value):", False),
        ("/etc/hostname", 1, "anything at all here", False),
        ("absent.py", 1, "anything at all here", False),
    ],
)
def test_a_quote_counts_only_as_code_on_its_line(root: Path, rel: str, line: int, quote: str, found: bool) -> None:
    assert evidence.quote_found(root, rel, line, quote) is found


WORDS = "words_nobody_runs"


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("a.py", f'f"{WORDS} {{1}}"\n'),
        ("b.py", f'b"{WORDS}"\n'),
        ("c.pyi", f"x: int  # {WORDS}\n"),
        ("d.py", f"a = 1\r# {WORDS}\r"),
        ("e.yaml", f"a: 1\t# {WORDS}\n"),
        ("f.YML", f"# {WORDS}\n"),
        ("g.sh", f"true;# {WORDS}\n"),
        ("h.toml", f"a = 1# {WORDS}\n"),
        ("i.tf", f"// {WORDS}\n"),
        ("j.tf", f'a = "b" // {WORDS}\n'),
        ("k.tfvars", f"# {WORDS}\n"),
        ("l.hcl", f"a = 1 # {WORDS}\n"),
        ("m.yaml.tftpl", f"# {WORDS}\n"),
        (".gitignore", f"# {WORDS}\n"),
        ("requirements.in", f"# {WORDS}\n"),
        ("Dockerfile.persona", f"# {WORDS}\n"),
        ("n.sql", f"-- {WORDS}\n"),
        ("o.js", f"// {WORDS}\n"),
        ("p.yaml", f"a: don't # {WORDS}\n"),
        ("q.sh", f"echo 'never closed # {WORDS}\n"),
    ],
)
def test_a_comment_in_any_form_is_no_evidence(tmp_path: Path, rel: str, text: str) -> None:
    (tmp_path / rel).write_bytes(text.encode())
    line = 2 if "\r" in text else 1
    assert evidence.quote_found(tmp_path, rel, line, WORDS) is False


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("a.yaml", f'a: "see #12 {WORDS}"\n'),
        ("b.yaml", f"a: 'it # {WORDS}'\n"),
        ("c.tf", f'url = "https://x/\\"#//{WORDS}"\n'),
        ("d.sh", f"echo ${{#{WORDS}}}\n"),
        ("e.sql", f"select 1 -- trailing is kept {WORDS}\n"),
    ],
)
def test_a_mark_inside_code_is_no_comment(tmp_path: Path, rel: str, text: str) -> None:
    (tmp_path / rel).write_text(text, encoding="utf-8")
    assert evidence.quote_found(tmp_path, rel, 1, WORDS) is True


def test_a_python_path_is_also_searched_by_its_module_and_file_name() -> None:
    assert evidence.other_forms(["scripts/old_thing.py", "real_setting", "a/b.py"]) == [
        "scripts.old_thing",
        "old_thing",
    ]


def test_terms_are_the_names_a_text_uses() -> None:
    context = "The `real_setting` value and scripts/widget.py matter; see rec-123, dec-9 and plain-words only. `ab`"
    assert evidence.terms_of("Fix MAX_TRIES", "pkg/mod.py:12", context) == [
        "pkg/mod.py",
        "real_setting",
        "MAX_TRIES",
        "scripts/widget.py",
    ]


def test_every_file_outside_history_that_names_a_term_is_listed(root: Path) -> None:
    hits = evidence.files_naming(root, ["real_setting", "pkg/mod.py", "nowhere_at_all"])
    assert hits["real_setting"] == {
        "conf/a.yaml": (2, "real_setting: 5 # trailing_words_here"),
        "notes.md": (1, "real_setting is described here"),
    }
    assert list(hits["pkg/mod.py"]) == ["pkg/mod.py"] and hits["nowhere_at_all"] == {}
    assert evidence.files_naming(root, []) == {}


def test_a_name_very_many_files_hold_shows_nothing() -> None:
    many = {f"f{n}": (1, "x") for n in range(41)}
    assert evidence.counted({"wide": many, "narrow": {"f": (1, "x")}}) == {"narrow": {"f": (1, "x")}}
