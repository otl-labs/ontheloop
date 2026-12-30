"""The review-context fetch verb: shape, paging, merge-base texts, API errors and the no-op."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.personas import git_contents, resolve_pr, review_context, route

SHA = "a" * 40
BASE = "b" * 40
RES = {"resolved": True, "head_sha": SHA, "base_ref": "main", "number": 7, "change_id": "o/r#7"}


def _files() -> list[dict[str, Any]]:
    return [
        {"filename": "scripts/a.py", "status": "modified", "patch": "@@ -1 +1 @@\n-x\n+y"},
        {"filename": "tests/new.py", "status": "added", "patch": "@@ -0,0 +1 @@\n+z"},
        {"filename": "scripts/new_name.py", "status": "renamed", "previous_filename": "scripts/old.py"},
        {"filename": "src/gone.py", "status": "removed", "patch": "@@ -1 +0,0 @@\n-q"},
        {"filename": "docs/x.md", "status": "modified", "patch": "@@ -1 +1 @@\n-1\n+2"},
    ]


Contents = dict[str, Any]  # path -> content, or (mode, content)


def _split(value: Any) -> tuple[str, bytes]:
    return value if isinstance(value, tuple) else ("100644", value)


def _id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - a git object id


def _git_read(url: str, trees: dict[str, Contents]) -> tuple[int, bytes] | None:
    """The answer to a listing or content read over the named trees, or None for any other URL."""
    if "/git/trees/" in url:
        held = trees[url.split("/git/trees/")[1].split("?")[0]].items()
        rows = [{"path": p, "mode": _split(v)[0], "type": "blob", "sha": _id(_split(v)[1])} for p, v in held]
        return 200, json.dumps({"tree": rows, "truncated": False}).encode()
    if "/git/blobs/" in url:
        found = {_id(_split(v)[1]): _split(v)[1] for tree in trees.values() for v in tree.values()}
        wanted = url.rsplit("/", 1)[1]
        return (200, found[wanted]) if wanted in found else (404, b"")
    return None


def _write_copy(root: Path, contents: Contents) -> None:
    for path, value in contents.items():
        mode, data = _split(value)
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o755 if mode == "100755" else 0o644)


MOVE_BASE: Contents = {
    "scripts/a.py": b"x\n",
    "scripts/old.py": b"text of scripts/old.py",
    "src/gone.py": b"q\n",
    "docs/x.md": b"1\n",
    "kept.txt": b"kept\n",
}
HEAD_CONTENTS: Contents = {
    "scripts/a.py": b"y\n",
    "tests/new.py": b"z\n",
    "scripts/new_name.py": b"text of scripts/old.py",
    "docs/x.md": b"2\n",
    "kept.txt": b"kept\n",
}


def _comment(body: str, login: str, user_id: Any, kind: str = "User", association: str = "NONE") -> dict[str, Any]:
    return {"body": body, "author_association": association, "user": {"login": login, "id": user_id, "type": kind}}


class Api:
    def __init__(
        self,
        fail_on: str | None = None,
        runs: int = 150,
        roles: dict[str, Any] | None = None,
        base: Contents | None = None,
        head: Contents | None = None,
    ) -> None:
        self.base = dict(MOVE_BASE if base is None else base)
        self.head = dict(HEAD_CONTENTS if head is None else head)
        self.fail_on = fail_on
        self.roles = {"alice": "admin"} if roles is None else roles
        self.comments: list[dict[str, Any]] = [_comment("hi", "alice", 1), _comment("wake", "github-actions[bot]", 2, "Bot")]
        self.runs = runs
        self.calls: list[str] = []

    def get_json(self, path: str, token: Any) -> Any:
        self.calls.append(path)
        if self.fail_on and self.fail_on in path:
            raise RuntimeError("boom")
        if path.endswith("/pulls/7"):
            return {"author_association": "MEMBER", "user": {"login": "alice"}, "head": {"ref": "agent/x"}}
        raise AssertionError(path)

    def request(self, method: str, url: str, token: Any, body: Any = None, accept: str = "") -> tuple[int, bytes]:
        self.calls.append(url)
        if self.fail_on and self.fail_on in url:
            return 500, b"{}"
        base = dict(self.base)
        if "binary" in self.__dict__:
            base["scripts/old.py"] = b"\xff"
        found = _git_read(url, {BASE: base, SHA: self.head})
        if found is not None:
            return found
        if "/collaborators/" in url:
            role = self.roles.get(url.split("/collaborators/")[1].split("/")[0], 404)
            return (role, b"{}") if isinstance(role, int) else (200, json.dumps({"role_name": role}).encode())
        page = int(url.rsplit("page=", 1)[1])
        if "/check-runs" in url:
            rows = [
                {
                    "name": f"c{i}",
                    "status": "completed",
                    "conclusion": "success",
                    "output": {"summary": "s"},
                    "app": {"id": 5, "slug": "gha"},
                }
                for i in range(self.runs)
            ][(page - 1) * 100 : page * 100]
            return 200, json.dumps({"check_runs": rows}).encode()
        if "/comments" in url:
            return 200, json.dumps(self.comments if page == 1 else []).encode()
        raise AssertionError(url)


def _install(monkeypatch: pytest.MonkeyPatch, api: Api) -> None:
    monkeypatch.setattr(resolve_pr, "request", api.request)
    monkeypatch.setattr(resolve_pr, "get_json", api.get_json)
    monkeypatch.setattr(route, "changed_files", lambda *a, **k: (_files(), False, BASE))


def _prepared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, routes: list[str], head: Contents | None = None) -> None:
    monkeypatch.chdir(tmp_path)
    _write_copy(tmp_path / "snap", HEAD_CONTENTS if head is None else head)
    monkeypatch.setenv("PERSONA_SNAPSHOT", str(tmp_path / "snap"))
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared" / "resolution.json").write_text(json.dumps(RES))
    (tmp_path / "prepared" / "routes.json").write_text(json.dumps({"routes": routes}))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GH_TOKEN", "t")


def test_fetch_writes_the_review_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api()
    _install(monkeypatch, api)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert doc["merge_base_sha"] == BASE and doc["truncated"] is False
    assert doc["head_ref"] == "agent/x" and doc["body_author_association"] == "MEMBER"
    assert doc["comments"] == [
        {"body": "hi", "author_association": "NONE", "author_login": "alice"},
        {"body": "wake", "author_association": "NONE", "author_login": "github-actions[bot]"},
    ]
    assert len(doc["check_runs"]) == 150 and doc["check_runs"][0]["app_slug"] == "gha"
    assert set(doc["merge_base_texts"]) == {"scripts/a.py", "scripts/old.py", "src/gone.py"}
    assert doc["merge_base_texts"]["scripts/old.py"] == "text of scripts/old.py"
    assert [f["filename"] for f in doc["files"]][2] == "scripts/new_name.py"
    assert doc["files"][2]["previous_filename"] == "scripts/old.py"
    assert "+++ b/scripts/new_name.py" in doc["diff"]
    assert "diff --git a/scripts/old.py b/scripts/new_name.py" in doc["diff"]
    assert "+y" in doc["diff"]
    assert "files=5 truncated=false" in capsys.readouterr().out


def test_only_comments_from_recorded_authors_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api(
        roles={
            "owner": "admin",
            "keeper": "maintain",
            "agent": "write",
            "writer": "write",
            "triager": "triage",
            "reader": "read",
        }
    )
    api.comments = [
        _comment("k1", "owner", 1),
        _comment("k2", "github-actions[bot]", 2, kind="Bot"),
        _comment("k3", "agent", 77),
        _comment("k4", "keeper", 3),
        _comment("k5", "owner", 1),
        _comment("x1", "reader", 4, association="COLLABORATOR"),
        _comment("x2", "triager", 5, association="MEMBER"),
        _comment("x3", "writer", 6, association="OWNER"),
        _comment("x4", "gone", 7),
        _comment("x5", "other[bot]", 8, kind="Bot"),
        {"body": "x6", "author_association": "NONE", "user": None},
    ]
    _install(monkeypatch, api)
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: 77)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert [c["body"] for c in doc["comments"]] == ["k1", "k2", "k3", "k4", "k5"]
    lookups = [u for u in api.calls if "/collaborators/" in u]
    assert len(lookups) == len(set(lookups)) == 7
    assert not any("bot" in u for u in lookups)
    assert "comments=5 left_out=6" in capsys.readouterr().out


def test_awkward_author_fields_borrow_nothing_from_a_recorded_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api(roles={"owner": "admin", "agent": "write"})
    api.comments = [
        _comment("k1", "owner", 1),
        _comment("k2", "agent", 77),
        _comment("x1", "owner", 1, kind="Bot"),
        _comment("x2", "agent", "77"),
        _comment("x3", "agent", True),
        _comment("x4", "agent", None),
        _comment("x5", "github-actions[bot]", 2),
        _comment("x6", "", 77),
        {"body": "x7", "author_association": "OWNER"},
        {"body": "x8", "author_association": "OWNER", "user": {}},
    ]
    _install(monkeypatch, api)
    monkeypatch.setattr(resolve_pr, "agent_user_id", lambda: 77)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert [c["body"] for c in doc["comments"]] == ["k1", "k2"]
    assert "comments=2 left_out=8" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [403, 429, 500, ""])
def test_unreadable_author_role_is_input_incomplete(answer: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, Api(roles={"alice": answer}))
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    failure = json.loads((tmp_path / "prepared" / "failure-code_reviewer.json").read_text())
    assert failure["failure"] == "input_incomplete"
    assert not (tmp_path / "prepared" / "review-context.json").exists()


def test_fetch_error_is_input_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for failing in ("/check-runs", "/comments", "/pulls/7", "/git/trees/", "/git/blobs/"):
        api = Api(fail_on=failing)
        _install(monkeypatch, api)
        _prepared(tmp_path, monkeypatch, ["code_reviewer"])
        assert review_context.main([]) == 0
        failure = json.loads((tmp_path / "prepared" / "failure-code_reviewer.json").read_text())
        assert failure["failure"] == "input_incomplete"
        assert not (tmp_path / "prepared" / "review-context.json").exists()
        assert "failed: input_incomplete" in capsys.readouterr().out
        (tmp_path / "prepared" / "failure-code_reviewer.json").unlink()
        (tmp_path / "prepared" / "routes.json").unlink()
        (tmp_path / "prepared" / "resolution.json").unlink()
        (tmp_path / "prepared").rmdir()


def test_fetch_no_merge_base_or_unpaged_list_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api()
    _install(monkeypatch, api)
    monkeypatch.setattr(route, "changed_files", lambda *a, **k: (_files(), False, ""))
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    review_context.main([])
    assert "no merge base" in (tmp_path / "prepared" / "failure-code_reviewer.json").read_text()
    with pytest.raises(review_context.FetchError):
        monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (200, b'{"check_runs": 1}'))
        review_context._json_pages("/x", None, "check_runs")
    with pytest.raises(review_context.FetchError):
        monkeypatch.setattr(resolve_pr, "request", lambda *a, **k: (200, json.dumps([{}] * 100).encode()))
        review_context._json_pages("/x", None)


def test_fetch_non_utf8_base_text_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    api = Api()
    api.binary = True  # type: ignore[attr-defined]
    _install(monkeypatch, api)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    review_context.main([])
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert "scripts/old.py" not in doc["merge_base_texts"]


def test_fetch_is_a_noop_without_the_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Api()
    _install(monkeypatch, api)
    _prepared(tmp_path, monkeypatch, ["decision_scout"])
    assert review_context.main([]) == 0
    assert "review-context skip" in capsys.readouterr().out
    assert api.calls == [] and not (tmp_path / "prepared" / "review-context.json").exists()


def test_context_keeps_each_author_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, Api())
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert doc["body_author_login"] == "alice"
    assert [c["author_login"] for c in doc["comments"]] == ["alice", "github-actions[bot]"]


def test_moved_entry_keeps_count_and_one_diff_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = {f"data/old/f{i}": f"{i}\n".encode() for i in range(4)}
    new = {f"data/new/f{i}": f"{i}\n".encode() for i in range(4)}
    api = Api(base={**MOVE_BASE, **old}, head={**HEAD_CONTENTS, **new})
    _install(monkeypatch, api)
    moved = {"filename": "data/new/", "status": "moved_unchanged", "previous_filename": "data/old/", "count": 4}
    seen: dict[str, Any] = {}

    def fake(*a: Any, **k: Any) -> tuple[list[dict[str, Any]], bool, str]:
        seen.update(k)
        return [*_files(), moved], False, BASE

    monkeypatch.setattr(route, "changed_files", fake)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"], api.head)
    assert review_context.main([]) == 0
    doc = json.loads((tmp_path / "prepared" / "review-context.json").read_text())
    assert seen == {"patches": True}
    assert moved in doc["files"]
    assert "moved unchanged: data/old/ -> data/new/ (4 files, no content change)" in doc["diff"].split("\n")
    assert "patch omitted: data/new/" not in doc["diff"]


def test_base_text_is_read_for_a_package_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = [
        {"filename": f"packages/ontheloop-py/{rel}", "status": "modified"} for rel in ("src/ontheloop/paths.py", "setup.py")
    ]
    names = [item["filename"] for item in package]
    api = Api(base={**MOVE_BASE, **dict.fromkeys(names, b"1\n")}, head={**HEAD_CONTENTS, **dict.fromkeys(names, b"2\n")})
    _install(monkeypatch, api)
    monkeypatch.setattr(route, "changed_files", lambda *a, **k: ([*_files(), *package], False, BASE))
    _prepared(tmp_path, monkeypatch, ["code_reviewer"], api.head)
    assert review_context.main([]) == 0
    texts = json.loads((tmp_path / "prepared" / "review-context.json").read_text())["merge_base_texts"]
    assert set(texts) == {"scripts/a.py", "scripts/old.py", "src/gone.py", "packages/ontheloop-py/src/ontheloop/paths.py"}


def test_undeclared_source_roots_fail_the_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, Api())
    monkeypatch.setattr(route, "ROOT", tmp_path)
    _prepared(tmp_path, monkeypatch, ["code_reviewer"])
    assert review_context.main([]) == 0
    failure = json.loads((tmp_path / "prepared" / "failure-code_reviewer.json").read_text())
    assert failure["failure"] == "input_incomplete" and "[tool.mypy] files is not declared" in failure["detail"]
    assert not (tmp_path / "prepared" / "review-context.json").exists()


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base: Contents,
    head: Contents,
    files: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, str]:
    """(context, failure detail) of one fetch over the given contents and changed-file list."""
    _install(monkeypatch, Api(base=base, head=head))
    monkeypatch.setattr(route, "changed_files", lambda *a, **k: (files, False, BASE))
    _prepared(tmp_path, monkeypatch, ["code_reviewer"], head)
    assert review_context.main([]) == 0
    context = tmp_path / "prepared" / "review-context.json"
    failure = tmp_path / "prepared" / "failure-code_reviewer.json"
    if failure.exists():
        assert not context.exists()
        return None, json.loads(failure.read_text())["detail"]
    return json.loads(context.read_text()), ""


def _sections(diff: str) -> dict[str, str]:
    return {part.split("\n", 1)[0].rsplit(" b/", 1)[1]: part for part in ("\n" + diff).split("\ndiff --git ")[1:]}


def test_every_changed_file_has_its_contents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    long_old = "".join(f"old {i}\n" for i in range(5000)).encode()
    long_new = "".join(f"new {i}\n" for i in range(5000)).encode()
    base: Contents = {"big.txt": long_old, "gone.txt": b"was here\n", "tool.sh": b"echo\n", "from.txt": b"same\n"}
    head: Contents = {"big.txt": long_new, "empty.txt": b"", "tool.sh": ("100755", b"echo\n"), "to.txt": b"same\n"}
    files = [
        {"filename": "big.txt", "status": "modified"},
        {"filename": "gone.txt", "status": "removed"},
        {"filename": "empty.txt", "status": "added"},
        {"filename": "tool.sh", "status": "changed"},
        {"filename": "to.txt", "status": "renamed", "previous_filename": "from.txt"},
    ]
    doc, failure = _run(tmp_path, monkeypatch, base, head, files)
    assert doc is not None, failure
    assert [f["filename"] for f in doc["files"]] == [f["filename"] for f in files]
    sections = _sections(doc["diff"])
    assert sorted(sections) == sorted(f["filename"] for f in files)
    lines = sections["big.txt"].split("\n")
    assert all(f"-old {i}" in lines and f"+new {i}" in lines for i in range(5000))
    assert "-was here" in sections["gone.txt"].split("\n")
    assert "old mode 100644\nnew mode 100755" in sections["tool.sh"]
    assert sections["to.txt"].startswith("a/from.txt b/to.txt")
    assert "patch omitted" not in doc["diff"]


def test_a_changed_path_missing_from_the_list_is_input_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base: Contents = {"a": b"1\n", "b": b"1\n"}
    head: Contents = {"a": b"2\n", "b": b"2\n"}
    doc, failure = _run(tmp_path, monkeypatch, base, head, [{"filename": "a", "status": "modified"}])
    assert doc is None and "not named ['b']" in failure
    assert "not named ['b']" in capsys.readouterr().out


@pytest.mark.parametrize(
    "files",
    [
        [{"filename": "a", "status": "modified"}, {"filename": "other", "status": "modified"}],
        [{"filename": "a", "status": "modified"}, {"filename": "d/", "status": "moved_unchanged", "count": 1}],
    ],
)
def test_a_list_that_names_an_unchanged_path_is_input_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: list[dict[str, Any]]
) -> None:
    doc, failure = _run(tmp_path, monkeypatch, {"a": b"1\n"}, {"a": b"2\n"}, files)
    assert doc is None and failure


def test_copied_and_unchanged_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base: Contents = {"src": b"s\n", "kept": b"k\n"}
    head: Contents = {"src": b"s\n", "kept": b"k\n", "copy": b"s\nmore\n"}
    files = [
        {"filename": "copy", "status": "copied", "previous_filename": "src"},
        {"filename": "kept", "status": "unchanged"},
    ]
    doc, failure = _run(tmp_path, monkeypatch, base, head, files)
    assert doc is not None, failure
    assert list(_sections(doc["diff"])) == ["copy"] and "+more" in doc["diff"]


@pytest.mark.parametrize(
    ("content", "problem"),
    [(b"\xff\xfe", "not UTF-8 text"), (b"x" * (git_contents.LINE_LIMIT + 1), "a line is over")],
)
def test_a_head_content_without_an_entry_is_named_in_its_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes, problem: str
) -> None:
    files = [{"filename": "a", "status": "modified"}, {"filename": "f", "status": "added"}]
    doc, failure = _run(tmp_path, monkeypatch, {"a": b"1\n"}, {"a": b"2\n", "f": content}, files)
    assert doc is not None, failure
    section = _sections(doc["diff"])["f"].split("\n")
    assert len(section) == 2 and section[1].startswith(f"content not shown: {problem}")


def test_a_mode_change_shows_both_modes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    head: Contents = {"s": ("100755", b"x\n")}
    doc, failure = _run(tmp_path, monkeypatch, {"s": b"x\n"}, head, [{"filename": "s", "status": "modified"}])
    assert doc is not None, failure
    assert "old mode 100644\nnew mode 100755" in doc["diff"]


def test_an_old_line_over_the_limit_is_shown_cut(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    size = git_contents.LINE_LIMIT + 100
    base: Contents = {"a": b"w" * size + b"\n"}
    doc, failure = _run(tmp_path, monkeypatch, base, {"a": b"w\n"}, [{"filename": "a", "status": "modified"}])
    assert doc is not None, failure
    assert f"[line of {size} bytes, cut]" in doc["diff"]


def test_an_old_content_that_is_not_text_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base: Contents = {"tests/a.py": b"\xff\x00", "tests/b.py": b"\xff"}
    files = [{"filename": "tests/a.py", "status": "modified"}, {"filename": "tests/b.py", "status": "removed"}]
    doc, failure = _run(tmp_path, monkeypatch, base, {"tests/a.py": b"A = 1\n"}, files)
    assert doc is not None, failure
    sections = _sections(doc["diff"])
    assert "-[old content of 2 bytes, not UTF-8 text]" in sections["tests/a.py"]
    assert "-[old content of 1 bytes, not UTF-8 text]" in sections["tests/b.py"]
    assert doc["merge_base_texts"] == {}


def test_a_moved_folder_covers_only_its_unedited_pairs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base: Contents = {"old/a": b"a\n", "old/b": b"b\n"}
    head: Contents = {"new/a": b"a\n", "new/b": b"edited\n"}
    moved = {"filename": "new/", "previous_filename": "old/", "status": "moved_unchanged", "count": 2}
    doc, failure = _run(tmp_path, monkeypatch, base, head, [moved])
    assert doc is None and "does not pair 2 paths" in failure
