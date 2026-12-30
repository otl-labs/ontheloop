"""Mirror of scripts/checks/verification/_graduated_rerun_nodes.py (static pytest node-id resolution)."""

from pathlib import Path

import pytest

from scripts.checks.verification import _graduated_rerun_nodes as nodes

SAMPLE = """\
import pytest


def test_plain():
    pass


class TestOuter:
    def test_method(self):
        pass

    class TestInner:
        def test_deep(self):
            pass


@pytest.mark.integration
def test_marked():
    pass


@pytest.mark.integration
class TestMarkedClass:
    def test_in_marked(self):
        pass
"""


def _tree(tmp_path: Path, body: str = SAMPLE) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(body, encoding="utf-8")
    return tmp_path


class TestResolve:
    def test_function_class_nested_and_param(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        ids = [
            "tests/test_x.py::test_plain",
            "tests/test_x.py::TestOuter::test_method",
            "tests/test_x.py::TestOuter::TestInner::test_deep",
            "tests/test_x.py::test_plain[a-b]",
        ]
        assert nodes.unresolved_nodes(ids, root) == []

    def test_bare_file_and_directory(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        assert nodes.unresolved_nodes(["tests/test_x.py", "tests"], root) == []

    def test_missing_file_unresolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        assert nodes.unresolved_nodes(["tests/nope.py::test_a"], root) == ["tests/nope.py::test_a"]

    def test_missing_function_unresolved(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        missing = nodes.unresolved_nodes(["tests/test_x.py::test_gone", "tests/test_x.py::TestOuter::test_gone"], root)
        assert missing == ["tests/test_x.py::test_gone", "tests/test_x.py::TestOuter::test_gone"]

    def test_flags_and_expressions_skipped(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        args = ["-q", "-k", "not a_node", "-m", "not integration", "--tb=short", "tests/test_x.py::test_plain"]
        assert nodes.node_arguments(args) == ["tests/test_x.py::test_plain"]
        assert nodes.unresolved_nodes(args, root) == []

    def test_foreign_base_class_is_lenient_local_base_is_checked(self, tmp_path: Path) -> None:
        body = "class Base:\n    def test_a(self): pass\n\nclass TestA(Base):\n    pass\n\nclass TestB(Other):\n    pass\n"
        root = _tree(tmp_path, body)
        assert nodes.unresolved_nodes(["tests/test_x.py::TestA::test_a", "tests/test_x.py::TestB::test_any"], root) == []
        assert nodes.unresolved_nodes(["tests/test_x.py::TestA::test_gone"], root) == ["tests/test_x.py::TestA::test_gone"]

    def test_integration_marker_detected(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        assert nodes.can_select_integration(["tests/test_x.py::test_marked"], root)
        assert nodes.can_select_integration(["tests/test_x.py::TestMarkedClass::test_in_marked"], root)
        assert nodes.can_select_integration(["tests/test_x.py", "-k", "something"], root)
        assert nodes.can_select_integration(["tests"], root)
        assert not nodes.can_select_integration(["tests/test_x.py::test_plain"], root)
        assert not nodes.can_select_integration(["tests/test_x.py::TestOuter::test_method"], root)

    def test_module_pytestmark_marks_every_node(self, tmp_path: Path) -> None:
        root = _tree(tmp_path, "import pytest\npytestmark = pytest.mark.integration\n\ndef test_a(): pass\n")
        assert nodes.can_select_integration(["tests/test_x.py::test_a"], root)


class TestEdges:
    def test_unparseable_file_is_unresolved_and_not_integration(self, tmp_path: Path) -> None:
        root = _tree(tmp_path, "def broken(:\n")
        assert nodes.unresolved_nodes(["tests/test_x.py::test_a"], root) == ["tests/test_x.py::test_a"]
        assert not nodes.can_select_integration(["tests/test_x.py::test_a", "tests/test_x.py", "tests"], root)

    def test_missing_target_cannot_select_integration(self, tmp_path: Path) -> None:
        assert not nodes.can_select_integration(["nowhere.py"], _tree(tmp_path))

    def test_marker_shapes(self, tmp_path: Path) -> None:
        body = "import pytest\npytestmark = [pytest.mark.slow, pytest.mark.integration]\nx = 1\ndef test_a(): pass\n"
        assert nodes.can_select_integration(["tests/test_x.py::test_a"], _tree(tmp_path, body))

    def test_class_level_pytestmark_and_call_decorator(self, tmp_path: Path) -> None:
        body = (
            "import pytest\n"
            "class TestA:\n"
            "    other = 1\n"
            "    pytestmark = pytest.mark.integration\n"
            "    def test_m(self): pass\n"
            "class TestB:\n"
            "    pytestmark = pytest.mark.slow\n"
            "    @pytest.mark.integration()\n"
            "    def test_n(self): pass\n"
            "    def test_o(self): pass\n"
        )
        root = _tree(tmp_path, body)
        assert nodes.can_select_integration(["tests/test_x.py::TestA::test_m"], root)
        assert nodes.can_select_integration(["tests/test_x.py::TestB::test_n"], root)
        assert not nodes.can_select_integration(["tests/test_x.py::TestB::test_o"], root)
        assert nodes.can_select_integration(["tests/test_x.py"], root)

    def test_unmarked_bare_file_and_missing_member_in_marker_walk(self, tmp_path: Path) -> None:
        root = _tree(tmp_path, "pytestmark = 5\nx = 1\nclass TestA:\n    y = 1\n    def test_m(self): pass\n")
        assert not nodes.can_select_integration(["tests/test_x.py"], root)
        assert not nodes.can_select_integration(["tests/test_x.py::TestA::test_gone"], root)

    def test_inherited_through_local_base_chain(self, tmp_path: Path) -> None:
        body = (
            "class Root:\n    def test_r(self): pass\n"
            "class Mid(Root):\n    pass\n"
            "class Leaf(Mid):\n    pass\n"
            "class Ext(Foreign):\n    pass\n"
            "class Wrapped(Ext):\n    pass\n"
            "def test_fn(): pass\n"
        )
        root = _tree(tmp_path, body)
        assert nodes.unresolved_nodes(["tests/test_x.py::Leaf::test_r", "tests/test_x.py::Wrapped::test_any"], root) == []
        assert nodes.unresolved_nodes(["tests/test_x.py::Leaf::test_gone", "tests/test_x.py::test_fn::inner"], root) == [
            "tests/test_x.py::Leaf::test_gone",
            "tests/test_x.py::test_fn::inner",
        ]

    def test_module_mark_on_bare_file_and_trivial_base(self, tmp_path: Path) -> None:
        root = _tree(tmp_path, "import pytest\npytestmark = pytest.mark.integration\n")
        assert nodes.can_select_integration(["tests/test_x.py"], root)
        body = "import unittest\nclass TestA(unittest.TestCase):\n    def test_m(self): pass\n"
        (tmp_path / "second").mkdir()
        root2 = _tree(tmp_path / "second", body)
        assert nodes.unresolved_nodes(["tests/test_x.py::TestA::test_gone"], root2) == ["tests/test_x.py::TestA::test_gone"]


HEADS = ("bin/venv-python", "python")


def _row(command: list[str], slot: str = "command_exit_zero") -> dict:
    return {"primitive_slot": slot, "check_spec": {"command": command}}


def _wrapped(script: str) -> dict:
    return _row(["bash", "-c", script])


def _passed(expected: str, command: list[str] | None = None, **spec: object) -> dict:
    row = _row(command or ["python", "-m", "pytest", "-q", "tests/test_x.py::test_plain"], "command_output_matches")
    row["check_spec"].update({"expected": expected, "use_regex": True, **spec})
    return row


def _with_expected(value: object) -> dict:
    row = _passed("3 passed")
    row["check_spec"]["expected"] = value
    return row


class TestPytestArgLists:
    @pytest.mark.parametrize("expected", ["3 passed", "12 passed", r"\d+ passed", " passed", "passed"])
    @pytest.mark.parametrize("head", HEADS)
    def test_passed_count_patterns_are_read(self, tmp_path: Path, expected: str, head: str) -> None:
        argv = [head, "-m", "pytest", "tests/test_x.py::test_plain", "-q", "--no-cov"]
        assert nodes.pytest_arg_lists(_passed(expected, argv), _tree(tmp_path), HEADS) == [argv[3:]]

    @pytest.mark.parametrize(
        "row",
        [
            *[
                _passed(expected)
                for expected in (
                    "",
                    "passed in",
                    "3 passed, 1 skipped",
                    r"\b3 passed\b",
                    r"(?s).*\b5 passed\b",
                    "3 failed",
                    "1 skipped",
                    "3  passed",
                    "\uff13 passed",
                    "3 passed\n",
                    "ok",
                )
            ],
            _passed("3 passed", use_regex=False),
            _passed("3 passed", use_regex=None),
            _passed("3 passed", use_regex="true"),
            _with_expected(3),
            *[
                _passed("3 passed", command)
                for command in (
                    ["python", "-m", "pytest", "tests/test_x.py", "-k", "plain"],
                    ["python", "-m", "pytest", "tests/test_x.py", "-m", "integration"],
                    ["python", "-m", "pytest", "--deselect=tests/test_x.py::test_plain", "tests/test_x.py"],
                    ["python", "-m", "pytest", "-x", "tests/test_x.py"],
                    ["python", "-m", "pytest", "scripts/test_x.py"],
                    ["python", "-m", "pytest", "tests/helper.py"],
                    ["python", "-m", "pytest", "tests/test_x.py::helper"],
                    ["python", "-m", "pytest", "-q"],
                    ["python", "-m", "pytest"],
                    ["python3", "-m", "pytest", "tests/test_x.py"],
                    ["/usr/bin/python", "-m", "pytest", "tests/test_x.py"],
                    ["bash", "-c", "python -m pytest tests/test_x.py"],
                    ["cat", "tests/test_x.py"],
                )
            ],
        ],
    )
    def test_passed_count_refused_forms(self, tmp_path: Path, row: dict) -> None:
        assert nodes.pytest_arg_lists(row, _tree(tmp_path), HEADS) is None

    def test_bash_call_with_no_path_stays_covered(self, tmp_path: Path) -> None:
        assert nodes.pytest_arg_lists(_wrapped("python -m pytest -q"), _tree(tmp_path), HEADS) == [["-q"]]

    def test_module_docstring_names_the_classifier(self) -> None:
        text = " ".join((nodes.__doc__ or "").split())
        assert "pytest_arg_lists" in text
        assert "no path argument counts as covered" in text

    def test_selector_and_plain_argv(self, tmp_path: Path) -> None:
        selector = {"primitive_slot": "test_selector", "check_spec": {"node_id": "tests/test_x.py::test_plain"}}
        assert nodes.pytest_arg_lists(selector, tmp_path, HEADS) == [["tests/test_x.py::test_plain"]]
        for head in ("bin/venv-python", "python"):
            row = _row([head, "-m", "pytest", "tests/test_x.py", "-k", "a"])
            assert nodes.pytest_arg_lists(row, tmp_path, HEADS) == [["tests/test_x.py", "-k", "a"]]

    def test_wrapped_segments_give_one_list_each(self, tmp_path: Path) -> None:
        root = _tree(tmp_path)
        (root / "tests" / "sub").mkdir()
        (root / "tests" / "sub" / "test_y.py").write_text("def test_y(): pass\n", encoding="utf-8")
        script = (
            "\nbin/venv-python -m pytest -q tests/test_x.py::test_plain &&\n"
            "  python -m pytest --no-cov 'tests/test_x.py::test_plain[a b]' && python -m pytest tests/sub\n\n"
            "python -m pytest tests/sub/test_y.py\n"
        )
        assert nodes.pytest_arg_lists(_wrapped(script), root, HEADS) == [
            ["-q", "tests/test_x.py::test_plain"],
            ["--no-cov", "tests/test_x.py::test_plain[a b]"],
            ["tests/sub"],
            ["tests/sub/test_y.py"],
        ]

    @pytest.mark.parametrize(
        "script",
        [
            "python -m pytest tests/test_x.py | cat",
            "python -m pytest tests/test_x.py > out.txt",
            "python -m pytest tests/test_x.py < in.txt",
            "python -m pytest $TARGET",
            "python -m pytest `echo tests`",
            "python -m pytest tests/test_x.py; true",
            "(python -m pytest tests/test_x.py)",
            "{ python -m pytest tests/test_x.py; }",
            "python -m pytest tests/test_*.py",
            "python -m pytest tests/test_?.py",
            "python -m pytest ~/tests/test_x.py",
            "python -m pytest tests/test_x.py # note",
            "python -m pytest \\\ntests/test_x.py",
            "python -m pytest tests/test_x.py &",
            "python -m pytest tests/test_x.py::test_a & true",
            "python -m pytest tests/test_x.py || true",
            "python -m pytest tests/test_x.py\r\n",
            "cd sub && python -m pytest tests/test_x.py",
            "X=1 python -m pytest tests/test_x.py",
            "python -m pytest tests/test_x.py && echo ok",
            "python3 -m pytest tests/test_x.py",
            "/usr/bin/python -m pytest tests/test_x.py",
            "timeout 5 python -m pytest tests/test_x.py",
            "python -m pytest 'tests/test_x.py",
            "python -m pytest tests/test_x.py &&",
            "python -m pytest tests/test_x.py &&\n",
            "&& python -m pytest tests/test_x.py",
            "python -m pytest tests/test_x.py\n&& python -m pytest tests/test_x.py",
            "python -m pytest tests/test_x.py && && python -m pytest tests/test_x.py",
            "",
            "python -m pytest -k plain tests/test_x.py",
            "python -m pytest -m integration tests/test_x.py",
            "python -m pytest --deselect=tests/test_x.py::test_plain tests/test_x.py",
            "python -m pytest --ignore tests/sub tests",
            "python -m pytest -x tests/test_x.py",
            "python -m pytest -qq tests/test_x.py",
            "python -m pytest tests",
            "python -m pytest tests/sub",
            "python -m pytest 'tests/test_[x].py'",
            "python -m pytest tests/test_x.py::helper",
            "python -m pytest tests/test_x.py::Other::test_method",
            "python -m pytest tests/test_x.py::TestOuter::helper",
            "python -m pytest scripts/test_x.py",
            "python -m pytest ./tests/test_x.py",
            "python -m pytest tests/../scripts/test_x.py",
            "python -m pytest tests/sub/../test_x.py",
            "python -m pytest tests/helpers.py",
            "python -m pytest tests/x_test.py",
            "python -m pytest tests/no_such_dir",
            "python -m pytest tests/README",
            "python -m pytest ''",
        ],
    )
    def test_refused_scripts(self, tmp_path: Path, script: str) -> None:
        root = _tree(tmp_path)
        (root / "tests" / "sub").mkdir()
        (root / "tests" / "README").write_text("x", encoding="utf-8")
        assert nodes.pytest_arg_lists(_wrapped(script), root, HEADS) is None

    def test_refused_records(self, tmp_path: Path) -> None:
        plain = "python -m pytest tests/test_x.py"
        for command in (["python", "-m", "pytest", "tests/test_x.py"], ["bash", "-c", plain]):
            assert nodes.pytest_arg_lists(_row(command, "command_output_matches"), tmp_path, HEADS) is None
        for command in (["bash", "-c"], ["bash", "-c", plain, "extra"], ["sh", "-c", plain], ["bash", "-ec", plain]):
            assert nodes.pytest_arg_lists(_row(command), tmp_path, HEADS) is None
        assert nodes.pytest_arg_lists(_row([]), tmp_path, HEADS) is None
        assert nodes.pytest_arg_lists({"primitive_slot": "command_exit_zero", "check_spec": None}, tmp_path, HEADS) is None


BANNER = "=========================== short test summary info ============================"


class TestFailureSummary:
    def test_ids_with_parameters_and_messages(self) -> None:
        lines = [
            BANNER,
            "FAILED tests/a.py::test_p[a b]",
            "FAILED tests/a.py::test_p[c - d] - AssertionError: value",
            "FAILED tests/a.py::TestK::test_m - assert [1] - 2",
            "ERROR tests/b.py - ImportError: x",
            "!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!",
            "================= 3 failed, 2 passed, 1 error in 61.41s (0:01:01) =================",
            "a-plugin-warning",
        ]
        assert nodes.failure_summary("\n".join(lines)) == (
            "failing: tests/a.py::TestK::test_m, tests/a.py::test_p[a b], tests/a.py::test_p[c - d], tests/b.py; "
            "3 failed, 2 passed, 1 error"
        )

    def test_nested_run_in_captured_output_is_ignored(self) -> None:
        inner = [BANNER, "FAILED inner.py::test_x - boom", "1 failed in 0.01s"]
        outer = [BANNER, "FAILED tests/a.py::test_outer - assert 1", "1 failed, 4 passed in 2.00s"]
        assert nodes.failure_summary("\n".join(inner + outer)) == "failing: tests/a.py::test_outer; 1 failed, 4 passed"
        # Under CI pytest prints a multi-line message whole in the summary, and stderr follows the count line.
        message = ["FAILED tests/a.py::test_raises - RuntimeError: out:", "ERROR db password is hunter2", "FAILED to reach it"]
        later = ["1 failed in 1.00s", "ERROR tests/c.py::test_logged_on_stderr_later"]
        summary = nodes.failure_summary("\n".join([BANNER, *message, *later]))
        assert summary == "failing: tests/a.py::test_raises; 1 failed"

    def test_bounded_in_count_and_length(self) -> None:
        lines = [BANNER, *(f"FAILED tests/a.py::test_{i}" for i in range(7)), "7 failed in 1.00s"]
        text = nodes.failure_summary("\n".join(lines))
        assert "test_4 (+2 more); 7 failed" in text
        assert "test_5" not in text
        long_id = "tests/a.py::test_p[" + "q" * 5000 + "]"
        assert nodes.failure_summary(f"{BANNER}\nFAILED {long_id}") == f"failing: {long_id[:300]}..."

    def test_no_ids(self) -> None:
        assert nodes.failure_summary("no tests ran in 0.02s") == "no tests ran"
        assert nodes.failure_summary("FAILED tests/a.py::test_x\nboom") == ""
        assert nodes.failure_summary("") == ""
