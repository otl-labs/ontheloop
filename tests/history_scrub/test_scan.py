"""scripts/history_scrub/scan.py over small real repositories with a planted value built at runtime."""

from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from scripts.history_scrub import rules as rl
from scripts.history_scrub import scan as sc
from tests.fixtures import rewritten_repo as rr


@pytest.fixture
def literals(tmp_path: Path) -> Path:
    path = tmp_path / "literals.txt"
    path.write_text(rr.TOKEN + "\n", encoding="utf-8")
    return path


def _repo(tmp_path: Path, steps: tuple[rr.Step, ...] = rr.DEFAULT_STEPS) -> tuple[Path, list[str]]:
    root = tmp_path / "repo"
    rr.init(root)
    return root, rr.commit_steps(root, steps)


def _blob_count(root: Path) -> int:
    kinds = rr.git(root, "cat-file", "--batch-all-objects", "--batch-check=%(objecttype)").split()
    return kinds.count("blob")


def _scan(root: Path, literals: Path, *extra: str) -> int:
    return sc.main(["--repo", str(root), "--categories", "aws_account_id", "--literals-file", str(literals), *extra])


def test_reports_category_and_location_never_the_value(tmp_path: Path, literals: Path, capsys) -> None:
    root, shas = _repo(tmp_path)
    report_path = tmp_path / "report.json"
    assert _scan(root, literals, "--json", str(report_path)) == 0
    out = capsys.readouterr().out
    *hits, summary = out.splitlines()
    assert sorted(hits) == [
        "HIT category=aws_account_id kind=blob path=settings.txt",
        f"HIT category=aws_account_id kind=message commit={shas[3]}",
    ]
    assert summary == f"SCAN refs=1 blobs={_blob_count(root)} messages=5 hits=2"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    blob_hit = {"category": "aws_account_id", "kind": "blob", "where": "path=settings.txt", "binary": False}
    assert blob_hit in report["hits"] and report["blobs"] == _blob_count(root)
    assert rr.TOKEN not in out + report_path.read_text(encoding="utf-8")


def test_scans_identities_paths_ref_names_and_tag_messages(tmp_path: Path, literals: Path, capsys) -> None:
    named = f"dir/n{rr.TOKEN}.txt"
    steps = (rr.Step("init", {"README.md": "hello\n"}), rr.Step("named path", {named: "value {token}\n"}))
    root, shas = _repo(tmp_path, steps[:1])
    planted = {"GIT_AUTHOR_EMAIL": f"a{rr.TOKEN}@example.invalid", "GIT_COMMITTER_NAME": f"c{rr.TOKEN}"}
    shas += rr.commit_steps(root, steps[1:], planted)
    rr.git(root, "branch", f"feature/b{rr.TOKEN}", shas[0])
    rr.git(root, "tag", "-a", "v1", "-m", f"release {rr.TOKEN}", shas[0])
    tag = rr.git(root, "rev-parse", "refs/tags/v1")
    tree = rr.git(root, "rev-parse", f"{shas[1]}:dir")
    blob = rr.git(root, "rev-parse", f"{shas[1]}:{named}")
    assert _scan(root, literals) == 0
    out = capsys.readouterr().out
    for line in (
        f"HIT category=aws_account_id kind=ref target={shas[0]}",
        f"HIT category=aws_account_id kind=author commit={shas[1]}",
        f"HIT category=aws_account_id kind=committer commit={shas[1]}",
        f"HIT category=aws_account_id kind=path object={tree}",
        f"HIT category=aws_account_id kind=blob object={blob}",
        f"HIT category=aws_account_id kind=tag object={tag}",
    ):
        assert line in out.splitlines()
    assert out.splitlines()[-1] == "SCAN refs=3 blobs=2 messages=3 hits=6" and rr.TOKEN not in out


def test_branches_mode_ignores_pull_refs(tmp_path: Path, literals: Path, capsys) -> None:
    root, shas = _repo(tmp_path, (rr.Step("init", {"README.md": "hello\n"}),))
    rr.git(root, "checkout", "-q", "-b", "pr")
    pull = rr.commit_steps(root, (rr.Step("pull head", {"leak.txt": "{token}\n"}),))[0]
    rr.git(root, "checkout", "-q", "main")
    rr.git(root, "update-ref", "refs/pull/1/head", pull)
    rr.git(root, "branch", "-D", "pr")
    assert _scan(root, literals, "--branches", "--fail-on-hit") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "SCAN refs=1 blobs=1 messages=1 hits=0"
    assert _scan(root, literals, "--all-refs", "--fail-on-hit") == 1
    assert "HIT category=aws_account_id kind=blob path=leak.txt" in capsys.readouterr().out


def test_fail_on_hit_exit_codes(tmp_path: Path, literals: Path, capsys) -> None:
    root, _ = _repo(tmp_path)
    assert _scan(root, literals) == 0
    assert _scan(root, literals, "--fail-on-hit") == 1
    clean, _ = _repo(tmp_path / "clean", (rr.Step("init", {"README.md": "hello\n"}),))
    assert _scan(clean, literals, "--fail-on-hit") == 0
    empty = tmp_path / "empty"
    rr.init(empty)
    assert _scan(empty, literals, "--fail-on-hit") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "SCAN refs=0 blobs=0 messages=0 hits=0"


def test_undefined_class_or_missing_literal_source_exits_2(tmp_path: Path, literals: Path, monkeypatch, capsys) -> None:
    root, _ = _repo(tmp_path)
    monkeypatch.delitem(rl.CLASSES, "FREEMAIL_ADDRESS", raising=False)
    assert (
        sc.main(["--repo", str(root), "--categories", "personal_email,aws_account_id", "--literals-file", str(literals)]) == 2
    )
    assert "class FREEMAIL_ADDRESS is undefined" in capsys.readouterr().err
    assert sc.main(["--repo", str(root), "--categories", "aws_account_id"]) == 2
    assert "no literal source" in capsys.readouterr().err
    assert _scan(tmp_path / "absent", literals) == 2
    assert "SCAN ERROR ScanError: git for-each-ref failed" in capsys.readouterr().err


def test_emitted_rules_remove_every_hit(tmp_path: Path, literals: Path, capsys) -> None:
    root, _ = _repo(tmp_path)
    emitted = tmp_path / "out" / "rules.txt"
    assert _scan(root, literals, "--emit-rules", str(emitted)) == 0
    assert stat.S_IMODE(emitted.stat().st_mode) == 0o600
    rules = rl.read(emitted)
    hits = 0
    for _sha, kind, _path, content in sc.objects(root, ["--branches", "--tags"]):
        data = sc.split_object(content)[1] if kind == "commit" else content
        hits += bool(rl.matched(data, rules))
        assert rl.matched(rl.apply(data, rules, blob=kind == "blob"), rules) == []
    assert hits == 2 and rr.TOKEN not in capsys.readouterr().out


def test_binary_blob_hits_are_reported(tmp_path: Path, literals: Path, capsys) -> None:
    root, shas = _repo(tmp_path, (rr.Step("init", {"README.md": "hello\n"}),))
    (root / "blob.bin").write_bytes(b"\0" + rr.TOKEN.encode())
    rr.git(root, "add", "-A")
    rr.git(root, "commit", "-q", "-m", "binary")
    assert _scan(root, literals) == 0
    assert "HIT category=aws_account_id kind=blob path=blob.bin binary=yes" in capsys.readouterr().out.splitlines()
    data = (root / "blob.bin").read_bytes()
    assert rl.apply(data, [rl.literal_rule(rr.TOKEN)]) == data


def test_a_missing_object_stops_the_read(tmp_path: Path) -> None:
    root, shas = _repo(tmp_path, (rr.Step("init", {"README.md": "hello\n"}),))
    with sc.CatFile(root) as objects:
        assert objects.read(shas[0])[0] == "commit"
        with pytest.raises(sc.ScanError, match="missing"):
            objects.read("f" * 40)
    blob = rr.git(root, "rev-parse", "HEAD:README.md")
    (root / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    with pytest.raises(sc.ScanError, match="git rev-list or cat-file failed"):
        list(sc.objects(root, ["--branches"]))
    with pytest.raises(sc.ScanError, match="an object rev-list listed is missing"):
        list(sc.objects(root, ["--branches", "--missing=print"]))


def test_signed_headers_join_their_continuation_lines() -> None:
    raw = b"tree t\nparent p\ngpgsig -----BEGIN-----\n line one\n \n -----END-----\nauthor a\n\nmessage\n\nbody\n"
    headers, message = sc.split_object(raw)
    assert headers == [
        (b"tree", b"t"),
        (b"parent", b"p"),
        (b"gpgsig", b"-----BEGIN-----\nline one\n\n-----END-----"),
        (b"author", b"a"),
    ]
    assert message == b"message\n\nbody\n" and sc.header(headers, b"gpgsig").endswith(b"-----END-----")
