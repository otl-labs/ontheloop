"""scripts/history_scrub/verify.py: the equality proof over an original and a rewritten repository, and --skip-diff."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from scripts.history_scrub import commit_map
from scripts.history_scrub import rules as rl
from scripts.history_scrub import verify as vf
from src.persona_hosts import load_pin
from tests.fixtures import rewritten_repo as rr

REPO = Path(__file__).resolve().parents[2]


def _args(tmp_path: Path, pair: rr.Pair) -> list[str]:
    rules = tmp_path / "rules.txt"
    if not rules.exists():
        rl.write(rules, [rl.literal_rule(rr.TOKEN)])
        (tmp_path / "literals.txt").write_text(rr.TOKEN + "\n", encoding="utf-8")
    return [
        "--original", str(pair.original), "--rewritten", str(pair.rewritten),
        "--text-rules", str(rules), "--message-rules", str(rules), "--filter-repo-map", str(pair.map_file),
        "--categories", "aws_account_id", "--literals-file", str(tmp_path / "literals.txt"),
        "--map-out", str(tmp_path / "commit-map.txt"), "--expected-refs-out", str(tmp_path / "expected-refs.txt"),
        "--root", str(REPO),
    ]  # fmt: skip


def _changed(steps: tuple[rr.Step, ...], index: int, **files: rr.Content) -> tuple[rr.Step, ...]:
    edited = rr.Step(steps[index].message, {**steps[index].files, **files})
    return (*steps[:index], edited, *steps[index + 1 :])


def test_passes_on_a_rules_only_rewrite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pair = rr.pair(tmp_path)
    assert vf.main(_args(tmp_path, pair)) == 0, capsys.readouterr()
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "CHANGED_PATH path=settings.txt deploy_input=no",
        "VERIFY OK refs=1 rewritten_commits=4 map_rows=4 changed_paths=1 deploy_inputs_changed=0",
    ]
    assert rr.TOKEN not in out


def test_a_branch_tip_holding_a_hit_passes_when_only_the_rules_changed_it(tmp_path: Path, capsys) -> None:
    pair = rr.pair(tmp_path, held=1)
    assert rr.TOKEN in rr.git(pair.original, "show", "held:settings.txt")
    assert vf.main(_args(tmp_path, pair)) == 0, capsys.readouterr()
    assert capsys.readouterr().out.splitlines()[-1].startswith("VERIFY OK refs=2 rewritten_commits=4")
    rr.git(pair.original, "branch", "-f", "held", pair.old[2])
    assert vf.main(_args(tmp_path, pair)) == 1
    out = capsys.readouterr().out.splitlines()
    assert f"VERIFY FAIL commit={pair.old[2]} field=tip_tree ref=refs/heads/held" in out


def _blob(p: rr.Pair) -> str:
    return f"VERIFY FAIL commit={p.old[2]} field=blob path=src/app.py"


def _extra_branch(tmp: Path) -> tuple[rr.Pair, str]:
    p = rr.pair(tmp)
    rr.git(p.rewritten, "branch", "extra", p.new[1])
    return p, f"VERIFY FAIL commit={p.new[1]} field=ref_set ref=refs/heads/extra"


def _misparented(tmp: Path) -> tuple[rr.Pair, str]:
    steps = rr.DEFAULT_STEPS
    p = rr.pair(tmp, steps, (*steps[:2], rr.Step("extra"), *steps[2:]))
    rr.filter_repo_map(p.map_file, {o: p.new[i if i < 2 else i + 1] for i, o in enumerate(p.old)})
    return p, f"VERIFY FAIL commit={p.old[2]} field=parents"


def _unmapped(tmp: Path) -> tuple[rr.Pair, str]:
    p = rr.pair(tmp)
    rr.filter_repo_map(p.map_file, {o: n for o, n in zip(p.old, p.new) if o != p.old[1]})
    return p, f"VERIFY FAIL commit={p.old[1]} field=map"


STEPS = rr.DEFAULT_STEPS
CASES: dict[str, Callable[[Path], tuple[rr.Pair, str]]] = {
    "blob": lambda t: (p := rr.pair(t, STEPS, _changed(STEPS, 2, **{"src/app.py": "v2!\n"})), _blob(p)),
    "message": lambda t: (
        p := rr.pair(t, STEPS, (*STEPS[:3], rr.Step("note {token} elsewhere", STEPS[3].files), STEPS[4])),
        f"VERIFY FAIL commit={p.old[3]} field=message",
    ),
    "path": lambda t: (
        p := rr.pair(t, STEPS, _changed(STEPS, 1, **{"extra.txt": "x\n"})),
        f"VERIFY FAIL commit={p.old[1]} field=tree_shape path=/",
    ),
    "author": lambda t: (
        p := rr.pair(t, env={"GIT_AUTHOR_NAME": "U"}),
        f"VERIFY FAIL commit={p.old[0]} field=author",
    ),
    "committer": lambda t: (
        p := rr.pair(t, env={"GIT_COMMITTER_NAME": "C"}),
        f"VERIFY FAIL commit={p.old[0]} field=committer",
    ),
    "parents": _misparented,
    "map": _unmapped,
    "ref_set": _extra_branch,
    "tip_tree": lambda t: (
        p := rr.pair(t, STEPS, _changed(STEPS, 4, **{"src/app.py": "v4!\n"})),
        f"VERIFY FAIL commit={p.old[-1]} field=tip_tree ref=refs/heads/main",
    ),
    "counts": lambda t: (
        p := rr.pair(t, STEPS, (*STEPS, rr.Step("extra"))),
        f"VERIFY FAIL commit={p.old[-1]} field=count ref=refs/heads/main",
    ),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_fails_naming_the_commit_on_any_other_difference(tmp_path: Path, case: str, capsys) -> None:
    pair, expected = CASES[case](tmp_path)
    assert vf.main(_args(tmp_path, pair)) == 1
    out = capsys.readouterr().out
    assert expected in out.splitlines(), out
    assert "VERIFY OK" not in out and not (tmp_path / "commit-map.txt").exists()


def _verify_lines(tmp_path: Path, pair: rr.Pair, capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
    (tmp_path / "expected-refs.txt").unlink(missing_ok=True)
    capsys.readouterr()
    code = vf.main(_args(tmp_path, pair))
    return code, [line for line in capsys.readouterr().out.splitlines() if line.startswith("VERIFY")]


@pytest.mark.parametrize("kind", ["branch", "tag"])
def test_fails_when_a_ref_points_at_an_unmapped_commit(tmp_path: Path, kind: str, capsys) -> None:
    """The ref moves to a mapped commit with the same parent, tree and counts as its own, so only the map tells."""
    pair = rr.pair(tmp_path)
    when = {"GIT_AUTHOR_DATE": "1700009999 +0000", "GIT_COMMITTER_DATE": "1700009999 +0000"}
    old, new = (
        rr.git(root, "commit-tree", f"{tips[-1]}^{{tree}}", "-p", tips[-2], "-m", "sibling", env=when)
        for root, tips in ((pair.original, pair.old), (pair.rewritten, pair.new))
    )
    rr.filter_repo_map(pair.map_file, {**dict(zip(pair.old, pair.new)), old: new})
    rr.git(pair.original, kind, "side", old)
    rr.git(pair.rewritten, kind, "side", new)
    code, lines = _verify_lines(tmp_path, pair, capsys)
    assert code == 0 and lines[0].startswith("VERIFY OK refs=2"), lines
    rr.git(pair.rewritten, kind, "-f", "side", pair.new[-1])
    name = f"refs/{'heads' if kind == 'branch' else 'tags'}/side"
    assert _verify_lines(tmp_path, pair, capsys) == (1, [f"VERIFY FAIL commit={old} field=target ref={name}"])
    assert not (tmp_path / "expected-refs.txt").exists()


@pytest.mark.parametrize("message", ["another release", "release", None])
def test_fails_naming_the_tag_when_a_tag_differs_beyond_the_rules(tmp_path: Path, message: str | None, capsys) -> None:
    """An annotated tag fails whether its rewritten counterpart differs, matches, or (None) is a lightweight tag."""
    pair = rr.pair(tmp_path)
    rr.git(pair.original, "tag", "-a", "-m", "release", "v1", pair.old[-1])
    rr.git(pair.rewritten, "tag", *(["-a", "-m", message] if message else []), "v1", pair.new[-1])
    tag = rr.git(pair.original, "rev-parse", "refs/tags/v1")
    assert _verify_lines(tmp_path, pair, capsys) == (1, [f"VERIFY FAIL commit={tag} field=target ref=refs/tags/v1"])


def test_writes_the_map_and_expected_refs(tmp_path: Path, capsys) -> None:
    pair = rr.pair(tmp_path)
    rr.git(pair.original, "tag", "v1", pair.old[0])
    rr.git(pair.rewritten, "tag", "v1", pair.new[0])
    assert vf.main(_args(tmp_path, pair)) == 0
    forward, _ = commit_map.parse((tmp_path / "commit-map.txt").read_text(encoding="utf-8"), "map")
    assert forward == {o: n for o, n in zip(pair.old, pair.new) if o != n} and len(forward) == 4
    expected = (tmp_path / "expected-refs.txt").read_text(encoding="utf-8")
    assert expected == f"{pair.new[-1]} refs/heads/main\n{pair.new[0]} refs/tags/v1\n"
    assert capsys.readouterr().out.splitlines()[-1].startswith("VERIFY OK refs=2 rewritten_commits=4 map_rows=4")


def test_reports_changed_paths_and_deploy_inputs(tmp_path: Path, capsys) -> None:
    named = f"cfg-{rr.TOKEN}.txt"
    steps = (rr.Step("init", {"README.md": "hello\n"}), rr.Step("planted", {"src/app.py": "{token}\n", named: "{token}\n"}))
    pair = rr.pair(tmp_path, steps)
    blob = rr.git(pair.original, "rev-parse", f"{pair.old[1]}:{named}")
    assert vf.main(_args(tmp_path, pair)) == 1
    out = capsys.readouterr().out.splitlines()
    is_input = vf.deploy_inputs(REPO)("src/app.py")
    assert out[:2] == [
        f"CHANGED_PATH object={blob} deploy_input=no",
        f"CHANGED_PATH path=src/app.py deploy_input={'yes' if is_input else 'no'}",
    ]
    tree = rr.git(pair.rewritten, "rev-parse", f"{pair.new[1]}^{{tree}}")
    assert f"VERIFY FAIL commit=- field=scan_path object={tree}" in out and rr.TOKEN not in "\n".join(out)


def test_an_identical_subtree_pair_at_two_paths_reports_both_paths(tmp_path: Path, capsys) -> None:
    deploy_input = load_pin(REPO).files[0]
    directory, name = deploy_input.rsplit("/", 1)
    planted = {f"copy/{name}": "{token}\n", deploy_input: "{token}\n"}
    pair = rr.pair(tmp_path, (rr.Step("init", {"README.md": "hello\n"}), rr.Step("planted", planted)))
    assert rr.git(pair.original, "rev-parse", f"{pair.old[1]}:copy") == rr.git(
        pair.original, "rev-parse", f"{pair.old[1]}:{directory}"
    )
    assert vf.main(_args(tmp_path, pair)) == 0
    out = capsys.readouterr().out.splitlines()
    assert (
        f"CHANGED_PATH path={deploy_input} deploy_input=yes" in out and f"CHANGED_PATH path=copy/{name} deploy_input=no" in out
    )
    assert out[-1].endswith("changed_paths=2 deploy_inputs_changed=1")


def test_deploy_inputs_follow_the_lambda_manifests_and_the_persona_image(monkeypatch) -> None:
    import scripts.lambda_manifest as manifest

    is_input = vf.deploy_inputs(REPO)
    pattern = manifest.derive_lambda_file_patterns()[0]
    pin = load_pin(REPO)
    assert is_input(pattern + ("x.py" if pattern.endswith("/") else "")) and is_input(pin.files[0])
    assert not is_input("no/such/history-scrub-path.txt")
    monkeypatch.setattr(manifest, "derive_lambda_file_patterns", list)
    with pytest.raises(vf.VerifyError, match="no Lambda file pattern"):
        vf.deploy_inputs(REPO)


def _junit(path: Path, cases: list[tuple[str, str, str]]) -> Path:
    """(classname, name, outcome) rows; outcome is 'pass', 'fail' or 'skip:<message>'."""
    body = []
    for classname, name, outcome in cases:
        inner = ""
        if outcome == "fail":
            inner = '<failure message="boom">boom</failure>'
        elif outcome.startswith("skip:"):
            inner = f'<skipped type="pytest.skip" message="{outcome[5:]}">x</skipped>'
        body.append(f'<testcase classname="{classname}" name="{name}">{inner}</testcase>')
    path.write_text(f'<testsuites><testsuite name="pytest">{"".join(body)}</testsuite></testsuites>', encoding="utf-8")
    return path


def _control(tmp_path: Path) -> Path:
    control = tmp_path / "control"
    (control / "tests").mkdir(parents=True)
    (control / "tests" / "test_x.py").write_text(
        "import pytest\n\n\n"
        "def test_topology():\n    pytest.skip('env: same reason')\n\n\n"
        "def test_passes():\n    pass\n\n\n"
        "class TestC:\n    def test_other(self):\n        pytest.skip('env: another reason')\n\n\n"
        "def test_fails():\n    assert False\n",
        encoding="utf-8",
    )
    (control / "tests" / "test_mod.py").write_text(
        "import pytest\n\npytest.skip('module gone', allow_module_level=True)\n", encoding="utf-8"
    )
    return control


def test_skip_diff_names_tests_skipped_only_after(tmp_path: Path, capsys) -> None:
    before = _junit(
        tmp_path / "before.xml", [("tests.test_x", "test_old", "skip:old"), ("tests.test_x", "test_topology", "pass")]
    )
    after = _junit(
        tmp_path / "after.xml",
        [("tests.test_x", "test_old", "skip:old"), ("tests.test_x", "test_topology", "skip:env: same reason")],
    )
    assert vf.main(["--skip-diff", str(before), str(after), "--control", str(_control(tmp_path))]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "NEW_SKIP tests/test_x.py::test_topology cause=topology",
        "SKIP_DIFF new=1 rewrite=0 control_failed=0",
    ]


def test_skip_diff_attributes_each_new_skip_by_the_control_run(tmp_path: Path, capsys) -> None:
    rows = [
        ("tests.test_x", "test_topology", "skip:env: same reason"),
        ("tests.test_x", "test_passes", "skip:env: blind on a rewritten sha"),
        ("tests.test_x.TestC", "test_other", "skip:env: blind on a rewritten sha"),
        ("tests.test_x", "test_fails", "skip:env: blind on a rewritten sha"),
        ("", "tests.test_mod", "skip:collection skipped"),
        ("tests.test_gone", "test_absent", "skip:env: gone"),
    ]
    after = _junit(tmp_path / "after.xml", rows)
    after.write_text(
        after.read_text(encoding="utf-8").replace(
            'message="collection skipped">x',
            "message=\"collection skipped\">('/x/tests/test_mod.py', 3, 'Skipped: module gone')",
        ),
        encoding="utf-8",
    )
    before = _junit(tmp_path / "before.xml", [])
    assert vf.main(["--skip-diff", str(before), str(after), "--control", str(_control(tmp_path))]) == 1
    assert sorted(capsys.readouterr().out.splitlines()) == [
        "NEW_SKIP tests.test_gone::test_absent cause=control_failed",
        "NEW_SKIP tests/test_mod.py cause=topology",
        "NEW_SKIP tests/test_x.py::TestC::test_other cause=rewrite",
        "NEW_SKIP tests/test_x.py::test_fails cause=control_failed",
        "NEW_SKIP tests/test_x.py::test_passes cause=rewrite",
        "NEW_SKIP tests/test_x.py::test_topology cause=topology",
        "SKIP_DIFF new=6 rewrite=2 control_failed=2",
    ]


def test_a_changed_submodule_pointer_fails_naming_its_path(tmp_path: Path) -> None:
    shas = []
    for name, pointer in (("original", "a" * 40), ("rewritten", "b" * 40)):
        root = tmp_path / name
        rr.init(root)
        rr.git(root, "update-index", "--add", "--cacheinfo", f"160000,{pointer},vendored")
        rr.git(
            root,
            "commit",
            "-q",
            "-m",
            "pin",
            env={"GIT_AUTHOR_DATE": "1700000000 +0000", "GIT_COMMITTER_DATE": "1700000000 +0000"},
        )
        shas.append(rr.git(root, "rev-parse", "HEAD"))
    outcome, _ = vf.verify(tmp_path / "original", tmp_path / "rewritten", dict([shas]), [], [], [], lambda path: False)
    assert f"VERIFY FAIL commit={shas[0]} field=submodule path=vendored" in outcome.failures


def test_inputs_verify_cannot_use_exit_2(tmp_path: Path, capsys) -> None:
    pair = rr.pair(tmp_path)
    args = _args(tmp_path, pair)
    assert vf.main(["--original", str(pair.original)]) == 2
    assert "missing --rewritten" in capsys.readouterr().err
    assert vf.main(["--skip-diff", "a.xml", "b.xml"]) == 2
    pair.map_file.write_text("not a map\n", encoding="utf-8")
    assert vf.main(args) == 2
    assert "not git-filter-repo's 'old new' header" in capsys.readouterr().err
    pair.map_file.write_text("old new\nabc def\n", encoding="utf-8")
    assert vf.main(args) == 2
    assert "line 2: not an '<old> <new>' row" in capsys.readouterr().err
