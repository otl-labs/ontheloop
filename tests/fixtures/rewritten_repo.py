"""A small real git repository, a rules-only rewrite of it with plain git, and the commit map between them (rec-5843).

build() replays every commit with git commit-tree (same author, committer, dates and parents mapped; each blob and the
message with the planted token replaced), commits the map on the rewritten main, points refs/remotes/origin/main at
it, deletes the old refs and prunes, so an old SHA no longer resolves. Also holds the shared CI run and deploy record
builders and tests/ci/test_deploy_gate.py's fake runs API. The planted token is built at runtime, so no literal of its
shape is committed.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Union

from scripts.ci import deploy_gate as dg
from scripts.history_scrub import commit_map

TOKEN = str(10**11 + 23456789)
MARKER = "[REDACTED:ACCOUNT_ID]"


Content = Union[str, Callable[[list[str]], str], None]


@dataclass(frozen=True)
class Step:
    """One commit: each file's text ('{token}' is planted), a callable of the SHAs so far, or None to delete it."""

    message: str
    files: dict[str, Content] = field(default_factory=dict)


DEFAULT_STEPS = (
    Step("init", {"README.md": "hello\n", "scripts/ci/deploy_gate.py": "gate\n"}),
    Step("add settings", {"settings.txt": "account={token}\n", "src/app.py": "v1\n"}),
    Step("drop settings", {"settings.txt": None, "src/app.py": "v2\n"}),
    Step("note {token} in a message", {"src/app.py": "v3\n"}),
    Step("tip", {"src/app.py": "v4\n", "terraform/personal/main.tf": "tf\n"}),
)


@dataclass(frozen=True)
class Rewritten:
    root: Path
    old: tuple[str, ...]
    new: tuple[str, ...]
    mapping: dict[str, str]
    head: str

    def tree(self, sha: str) -> str:
        return git(self.root, "rev-parse", f"{sha}^{{tree}}")

    def resolves(self, sha: str) -> bool:
        return (
            subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=self.root, capture_output=True).returncode == 0
        )


def git(root: Path, *args: str, stdin: str | None = None, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **(env or {})},
    )
    assert done.returncode == 0, f"git {args} failed: {done.stderr}"
    return done.stdout.strip()


def init(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "T")
    git(root, "config", "commit.gpgsign", "false")


def commit_steps(root: Path, steps: tuple[Step, ...], env: dict[str, str] | None = None) -> list[str]:
    shas = []
    for n, step in enumerate(steps):
        for rel, content in step.files.items():
            target = root / rel
            if content is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            text = content(shas) if callable(content) else content.replace("{token}", TOKEN)
            target.write_text(text, encoding="utf-8")
        git(root, "add", "-A")
        stamp = f"{1_700_000_000 + n * 60} +0000"
        message = step.message.format(token=TOKEN)
        git(root, "commit", "-q", "--allow-empty", "-m", message, env={**_dates(stamp, stamp), **(env or {})})
        shas.append(git(root, "rev-parse", "HEAD"))
    return shas


def _dates(author: str, committer: str) -> dict[str, str]:
    return {"GIT_AUTHOR_DATE": author, "GIT_COMMITTER_DATE": committer}


def _rewrite_tree(root: Path, sha: str, index: Path) -> str:
    env = {"GIT_INDEX_FILE": str(index)}
    git(root, "read-tree", "--empty", env=env)
    rows = []
    for entry in git(root, "ls-tree", "-r", sha).splitlines():
        meta, path = entry.split("\t", 1)
        mode, _kind, blob = meta.split()
        text = git(root, "cat-file", "blob", blob)
        if TOKEN in text:
            blob = git(root, "hash-object", "-w", "--stdin", stdin=text.replace(TOKEN, MARKER) + "\n")
        rows.append(f"{mode} {blob}\t{path}")
    if rows:
        git(root, "update-index", "--add", "--index-info", stdin="\n".join(rows) + "\n", env=env)
    return git(root, "write-tree", env=env)


def _identity(header: str, line: str) -> dict[str, str]:
    name, rest = line[len(header) + 1 :].split(" <", 1)
    email, stamp = rest.split("> ", 1)
    key = header.upper()
    return {f"GIT_{key}_NAME": name, f"GIT_{key}_EMAIL": email, f"GIT_{key}_DATE": stamp}


def rewrite(root: Path, old: list[str]) -> dict[str, str]:
    """Replay `old` (oldest first) with the token replaced; returns old -> new for every commit."""
    mapping: dict[str, str] = {}
    index = root / ".git" / "rewrite-index"
    for sha in old:
        raw = git(root, "cat-file", "commit", sha)
        headers, _, message = raw.partition("\n\n")
        env: dict[str, str] = {}
        parents: list[str] = []
        for line in headers.splitlines():
            if line.startswith("parent "):
                parents += ["-p", mapping[line.split()[1]]]
            elif line.startswith(("author ", "committer ")):
                env.update(_identity(line.split()[0], line))
        tree = _rewrite_tree(root, sha, index)
        body = message.replace(TOKEN, MARKER) + "\n"
        mapping[sha] = git(root, "commit-tree", "--no-gpg-sign", tree, *parents, stdin=body, env=env)
    index.unlink(missing_ok=True)
    return mapping


def build(root: Path, steps: tuple[Step, ...] = DEFAULT_STEPS, *, publish_map: bool = True) -> Rewritten:
    """The rewritten repository at `root`: map committed at origin/main (or only in the working tree), old SHAs pruned."""
    init(root)
    old = commit_steps(root, steps)
    full = rewrite(root, old)
    new = [full[sha] for sha in old]
    git(root, "reset", "-q", "--hard", new[-1])
    mapping = {o: n for o, n in full.items() if o != n}
    target = root / commit_map.MAP_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(commit_map.render(mapping), encoding="utf-8")
    if publish_map:
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "commit map")
    head = git(root, "rev-parse", "HEAD")
    git(root, "update-ref", "refs/remotes/origin/main", head)
    git(root, "update-ref", "-d", "ORIG_HEAD")
    git(root, "reflog", "expire", "--expire=now", "--all")
    git(root, "gc", "-q", "--prune=now")
    built = Rewritten(root, tuple(old), tuple(new), mapping, head)
    assert not any(built.resolves(o) for o in mapping), "an old SHA still resolves after the prune"
    return built


def filter_repo_map(path: Path, rows: dict[str, str]) -> Path:
    """`rows` in git-filter-repo's commit-map format: its padded 'old new' header, identity rows included."""
    path.write_text("old" + " " * 38 + "new\n" + "".join(f"{o} {n}\n" for o, n in rows.items()), encoding="utf-8")
    return path


@dataclass(frozen=True)
class Pair:
    original: Path
    rewritten: Path
    old: tuple[str, ...]
    new: tuple[str, ...]
    map_file: Path


def pair(
    tmp: Path,
    steps: tuple[Step, ...] = DEFAULT_STEPS,
    rewritten_steps: tuple[Step, ...] | None = None,
    env: dict[str, str] | None = None,
    held: int | None = None,
) -> Pair:
    """An original repository and a separate rewritten one: `rewritten_steps` (default `steps`, committed with `env`)
    replayed with the token replaced, refs/heads/main at the replay's tip, and a filter-repo map pairing the two
    histories commit by commit. Nothing is pruned; a test varies the steps or env to plant any other difference.
    `held` keeps a side branch 'held' at that commit in both repositories: with DEFAULT_STEPS, held=1 is a branch tip
    whose tree still holds the token while main's later commits removed it (plan amendment 1)."""
    original, rewritten = tmp / "original", tmp / "rewritten"
    init(original)
    old = commit_steps(original, steps)
    init(rewritten)
    source = commit_steps(rewritten, rewritten_steps or steps, env)
    full = rewrite(rewritten, source)
    new = [full[sha] for sha in source]
    git(rewritten, "update-ref", "refs/heads/main", new[-1])
    if held is not None:
        git(original, "branch", "held", old[held])
        git(rewritten, "branch", "held", new[held])
    return Pair(original, rewritten, tuple(old), tuple(new), filter_repo_map(tmp / "commit-map", dict(zip(old, new))))


def publish(built: Rewritten, rows: dict[str, str]) -> str:
    """Commit a map with `rows` added on top of origin/main and move origin/main to it; returns the new head."""
    target = built.root / commit_map.MAP_PATH
    target.write_text(commit_map.render({**built.mapping, **rows}), encoding="utf-8")
    git(built.root, "add", "-A")
    git(built.root, "commit", "-q", "-m", "commit map rows")
    head = git(built.root, "rev-parse", "HEAD")
    git(built.root, "update-ref", "refs/remotes/origin/main", head)
    return head


def ci_run(run_id: int, sha: str, tree_id: str | None, *, updated_at: str = "2026-01-01T00:00:00Z") -> dict[str, Any]:
    """A successful ci.yml push run recorded against `sha`; tree_id None omits head_commit (an old-style run)."""
    run: dict[str, Any] = {
        "id": run_id,
        "head_sha": sha,
        "conclusion": "success",
        "status": "completed",
        "run_attempt": 1,
        "updated_at": updated_at,
    }
    if tree_id is not None:
        run["head_commit"] = {"id": sha, "tree_id": tree_id}
    return run


class CiRuns:
    """Fake ci.yml runs and jobs API: every run added is green on the main-validate full-tier step."""

    def __init__(self) -> None:
        self.runs: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.queried: list[str] = []
        self._next = 700

    def green(self, sha: str, tree_id: str | None, *, event: str = "push") -> dict[str, Any]:
        self._next += 1
        run = ci_run(self._next, sha, tree_id)
        self.runs.setdefault((sha, event), []).append(run)
        return run

    def get(self, path: str) -> dict[str, Any]:
        if "/jobs" in path:
            step = {"name": dg.FULL_TIER_STEP, "conclusion": "success", "status": "completed"}
            return {"jobs": [{"name": dg.FULL_TIER_JOB, "conclusion": "success", "steps": [step]}]}
        query = dict(part.split("=", 1) for part in path.split("?", 1)[1].split("&"))
        self.queried.append(query["head_sha"])
        return {"workflow_runs": self.runs.get((query["head_sha"], query["event"]), [])}


def gate(built: Rewritten, tmp_path: Path, record_sha: str) -> tuple[int, str, list[str]]:
    """deploy_gate.resolve on `built` (one green run at its rewritten tip) with the one record at `record_sha`:
    (exit code, the manifest's reason or '', the GITHUB_OUTPUT lines). GITHUB_OUTPUT must name tmp_path/out.txt."""
    (tmp_path / "out.txt").write_text("", encoding="utf-8")
    api = CiRuns()
    api.green(built.new[-1], built.tree(built.new[-1]))
    manifest = tmp_path / "rw.json"
    rc = dg.resolve(
        "ducklake",
        False,
        str(manifest),
        api,
        dg.Git(str(built.root)),
        lambda c, f: record_sha,
        (["fn"], ("src",)),
        lambda c, f: {},
    )
    reason = json.loads(manifest.read_text(encoding="utf-8"))["reason"] if rc == 0 else ""
    return rc, reason, (tmp_path / "out.txt").read_text(encoding="utf-8").splitlines()


def record(sha: str | None, **extra: Any) -> dict[str, Any]:
    """A deploy record naming `sha` as its source_git_sha."""
    return {"source_git_sha": sha, **extra}


def approval_http(head_sha: str, title: str, run_id: int = 9) -> Callable[..., Any]:
    """A fake approved_text_github.http_get: one main-dispatched approval run recorded against `head_sha`, approved."""
    run = {
        "id": run_id,
        "path": ".github/workflows/approved-text-approval.yml",
        "display_title": title,
        "head_branch": "main",
        "status": "completed",
        "conclusion": "success",
        "head_sha": head_sha,
    }
    approval = {"state": "approved", "environments": [{"name": "approved-text"}], "user": {"login": "operator"}}

    def http_get(url: str, tok: str | None, timeout: float) -> Any:
        if url.endswith("/approvals"):
            return [approval]
        if url.endswith("/jobs"):
            return {"jobs": [{"name": "approve", "conclusion": "success"}]}
        return {"workflow_runs": [run]}

    return http_get


class FakeApi:
    """A runs and jobs API keyed by head SHA, with a failure switch (tests/ci/test_deploy_gate.py)."""

    def __init__(self) -> None:
        self.runs: dict[str, list[dict[str, Any]]] = {}
        self.jobs: dict[int, list[dict[str, Any]]] = {}
        self.fail = False
        self.paths: list[str] = []
        self._id = 100

    def add(
        self,
        sha: str,
        conclusion: str = "success",
        step: str = dg.FULL_TIER_STEP,
        step_conclusion: str = "success",
        job_conclusion: str = "success",
        updated: str = "2026-01-01T00:00:00Z",
    ) -> None:
        self._id += 1
        self.runs.setdefault(sha, []).append(
            {"id": self._id, "head_sha": sha, "conclusion": conclusion, "updated_at": updated}
        )
        steps = [{"name": step, "conclusion": step_conclusion}] if step else []
        self.jobs[self._id] = [{"name": dg.FULL_TIER_JOB, "conclusion": job_conclusion, "steps": steps}]

    def get(self, path: str) -> dict[str, Any]:
        self.paths.append(path)
        if self.fail:
            raise dg.GateError("boom")
        if "/jobs" in path:
            return {"jobs": self.jobs[int(path.split("/")[2])]}
        sha = path.split("head_sha=")[1].split("&")[0]
        assert "event=push" in path and "branch=main" in path
        return {"workflow_runs": self.runs.get(sha, [])}
