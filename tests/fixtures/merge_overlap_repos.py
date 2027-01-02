"""Shared fixtures for the merge-overlap tests: a local bare origin at <tmp>/otl-labs/ontheloop.git carrying main and
refs/pull/<N>/head, reached through a file:// URL, with remote.origin.url set to the GitHub https form and a
url.insteadOf mapping back to the file path. Test-only."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

from scripts.paths.roles import ROLES_REL
from scripts.paths.roots import FILES_REL
from tests.fixtures.project_root import project_file_rel

CONFIG_REL = "docs/contracts/project-configuration.yaml"
PERSONAS = ("code_reviewer", "decision_scout", "plan_critic")
FINGERPRINT_MODULES = (
    "scripts/contract_rules.py",
    "scripts/decisions_md.py",
    "scripts/platform_roadmap_gate_rules.py",
    "scripts/platform_roadmap_models.py",
    "scripts/platform_roadmap_state.py",
)
VERDICT_APP_ID = 900001
REAL_ROOT = Path(__file__).resolve().parents[2]
GITHUB_URL = "https://github.com/otl-labs/ontheloop"
_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_ALLOW_PROTOCOL": "file",
}


def git(repo: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **_ENV},
    )
    if check and result.returncode != 0:
        raise AssertionError(f"git {args} failed: {result.stderr}")
    return result.stdout.strip()


def write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def config_text(values: dict[str, str] | None = None, *, rows: bool = True, app_id: int | None = None) -> str:
    """A minimal project-configuration.yaml: the three gates rows (default in_session) and the verdict App row."""
    values = values or {}
    lines = ["settings:"]
    for index, persona in enumerate(PERSONAS if rows else ()):
        value = values.get(persona, "in_session")
        lines.append(f"  - id: gates.{persona}.verdict_source")
        lines.append(f"    defaults: {{local: {value}, cloud: {value}}}")
        if index == 0:
            shown = "null" if app_id is None else app_id
            lines.append("  - id: gates.verdict_app.app_id")
            lines.append(f"    defaults: {{local: {shown}, cloud: {shown}}}")
    if not rows:
        lines.append("  - id: other.setting")
    return "\n".join(lines) + "\n"


def local_config_text() -> str:
    """config_text plus the files key the path resolver reads from the checkout, for a test that edits it locally."""
    real = yaml.safe_load((REAL_ROOT / CONFIG_REL).read_text(encoding="utf-8"))["files"]
    return config_text() + yaml.safe_dump({"files": real})


def commit(repo: Path, rel: str, text: str, message: str = "change") -> str:
    write(repo, rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write_layout(repo: Path, roles_text: str | None = None) -> None:
    """The settings file and the role table the merge gate's scout-input leg resolves a project from."""
    write(repo, project_file_rel(), "schema_version: 1\n")
    write(repo, ROLES_REL, roles_text or (REAL_ROOT / ROLES_REL).read_text(encoding="utf-8"))


class Fixture:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.origin = tmp / "otl-labs" / "ontheloop.git"
        self.origin_url = f"file://{self.origin}"
        self.work = tmp / "work"
        self.origin.parent.mkdir(parents=True)
        self.work.mkdir()
        subprocess.run(["git", "init", "--bare", "-b", "main", str(self.origin)], check=True, capture_output=True)
        git(self.work, "init", "-b", "main")
        git(self.work, "remote", "add", "origin", self.origin_url)
        write_layout(self.work)
        commit(self.work, "a.txt", "a\n", "seed")
        commit(self.work, "b.txt", "b\n", "seed b")
        commit(self.work, CONFIG_REL, config_text(), "seed config")
        git(self.work, "push", "-u", "origin", "main")
        self.app_id: int | None = None
        self.set_github_identity(self.work)
        self.set_required(["pr-validate", "terraform-validate"])

    def set_github_identity(self, repo: Path, url: str = GITHUB_URL) -> None:
        git(repo, "config", "remote.origin.url", url)
        git(repo, "config", f"url.{self.origin_url}.insteadOf", url)

    def set_required(self, contexts: list[str] | None) -> None:
        """Write the file:// API seam's rules/branches/main answer: one required_status_checks rule, or none."""
        rules: list[dict[str, object]] = [{"type": "deletion"}]
        if contexts:
            checks = [{"context": c} for c in contexts]
            rules.append({"type": "required_status_checks", "parameters": {"required_status_checks": checks}})
        self.write_api("rules-branches-main.json", rules)

    def set_checks(self, sha: str, runs: list[dict[str, object]], total_count: int | None = None) -> None:
        body = {"total_count": len(runs) if total_count is None else total_count, "check_runs": runs}
        self.write_api(f"check-runs/{sha}.json", body)

    def write_api(self, rel: str, body: object) -> None:
        write(self.origin / "merge-gate-api", rel, json.dumps(body))

    @staticmethod
    def green_runs(app_id: int | None = None) -> list[dict[str, object]]:
        """The required checks, green; app_id also adds the verdict App's green persona-verdict-gate."""
        runs: list[dict[str, object]] = [
            {
                "id": i,
                "name": n,
                "status": "completed",
                "conclusion": "success",
                "started_at": "2026-11-12T10:00:00Z",
                "app": {"slug": "github-actions"},
            }
            for i, n in ((1, "pr-validate"), (2, "terraform-validate"))
        ]
        if app_id is not None:
            app = {"slug": "verdict-app", "id": app_id}
            runs.append({**runs[0], "id": 3, "name": "persona-verdict-gate", "app": app})
        return runs

    def head_of(self, number: int) -> str:
        return git(self.origin, "rev-parse", f"refs/pull/{number}/head")

    def branch_pr(self, number: int, rel: str, text: str, name: str = "pr", *, message: str | None = None) -> str:
        """Branch off main (the current main), commit one file, push it as refs/pull/<number>/head, back to main."""
        git(self.work, "checkout", "-q", "-b", name, "main")
        sha = commit(self.work, rel, text, message if message is not None else f"pr {number}")
        git(self.work, "push", "origin", f"HEAD:refs/pull/{number}/head")
        git(self.work, "checkout", "-q", "main")
        self.set_checks(sha, self.green_runs())
        return sha

    def advance_main(self, rel: str, text: str) -> str:
        git(self.work, "checkout", "-q", "main")
        sha = commit(self.work, rel, text, f"main {rel}")
        git(self.work, "push", "origin", "main")
        return sha

    def set_verdict_source(self, persona: str, value: str) -> str:
        """Advance main with one gates row changed (the others keep their value on main)."""
        self.sources = {**getattr(self, "sources", {}), persona: value}
        return self.advance_main(CONFIG_REL, config_text(self.sources, app_id=self.app_id))

    def set_verdict_app(self, app_id: int | None) -> str:
        """Advance main with the verdict App row changed (the gates rows keep their value on main)."""
        self.app_id = app_id
        return self.advance_main(CONFIG_REL, config_text(getattr(self, "sources", {}), app_id=app_id))

    def branch_pr_app(self, number: int, app_id: int | None, name: str = "pr") -> str:
        """Open a PR (branched off the current main) changing only the verdict App row."""
        return self.branch_pr(number, CONFIG_REL, config_text(getattr(self, "sources", {}), app_id=app_id), name=name)

    def branch_pr_switch(self, number: int, persona: str, value: str, name: str = "pr") -> str:
        """Open a PR (branched off the current main) changing only one gates row."""
        sources = {**getattr(self, "sources", {}), persona: value}
        return self.branch_pr(number, CONFIG_REL, config_text(sources, app_id=self.app_id), name=name)

    def clear_gate_rows(self) -> str:
        """Advance main with the three rows removed (the pre-adoption base)."""
        self.sources = {}
        self.app_id = None
        return self.advance_main(CONFIG_REL, config_text(rows=False))

    def update_pr(self, number: int, name: str = "pr") -> str:
        """Merge main into the PR branch and republish refs/pull/<number>/head."""
        git(self.work, "checkout", "-q", name)
        git(self.work, "merge", "-q", "--no-edit", "-X", "theirs", "main")
        git(self.work, "push", "-f", "origin", f"HEAD:refs/pull/{number}/head")
        sha = git(self.work, "rev-parse", "HEAD")
        git(self.work, "checkout", "-q", "main")
        self.set_checks(sha, self.green_runs())
        return sha

    def clone(self, dest_name: str, *, depth: int | None = None) -> Path:
        dest = self.tmp / dest_name
        args = ["clone", "-q", "-b", "main"]
        if depth:
            args += ["--depth", str(depth)]
        git(self.tmp, *args, self.origin_url, str(dest))
        self.set_github_identity(dest)
        return dest

    def fetch_refs(self, repo: Path, number: int) -> None:
        git(repo, "fetch", "-q", "origin", "main:refs/remotes/origin/main", f"+refs/pull/{number}/head:refs/pr/{number}")


def install_project(project: Path) -> None:
    """Copy the shim, adapter, predicate and bin/venv-python into a fixture project dir."""
    for rel in (
        ".claude/hooks/merge_gate.sh",
        ".claude/hooks/merge_gate.py",
        "scripts/session/merge_overlap.py",
        "scripts/session/merge_checks.py",
        "scripts/session/merge_scout_inputs.py",
        "scripts/session/session_trailer.py",
        "bin/venv-python",
    ):
        dest = project / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REAL_ROOT / rel, dest)
    ci = project / "scripts" / "ci"
    ci.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REAL_ROOT / "scripts/ci/push_scope.py", ci / "push_scope.py")
    for rel in (
        "scripts/ops_portal/__init__.py",
        "scripts/ops_portal/trailer_closure_gate.py",
        "scripts/paths/__init__.py",
        "packages/ontheloop-py/src/ontheloop/__init__.py",
        "packages/ontheloop-py/src/ontheloop/paths/__init__.py",
        "packages/ontheloop-py/src/ontheloop/paths/at_ref.py",
        "packages/ontheloop-py/src/ontheloop/paths/contracts.py",
        "packages/ontheloop-py/src/ontheloop/paths/roles.py",
        "packages/ontheloop-py/src/ontheloop/paths/roots.py",
    ):
        dest = project / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REAL_ROOT / rel, dest)
    for rel in (CONFIG_REL, FILES_REL, ROLES_REL):
        dest = project / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REAL_ROOT / rel, dest)
    write(project, project_file_rel(), "schema_version: 1\n")
    shutil.copytree(
        REAL_ROOT / "scripts/roadmap",
        project / "scripts/roadmap",
        ignore=shutil.ignore_patterns("__pycache__"),
        dirs_exist_ok=True,
    )
    for rel in FINGERPRINT_MODULES:
        shutil.copy2(REAL_ROOT / rel, project / rel)
    for pkg in ("scripts", "scripts/session"):
        (project / pkg / "__init__.py").touch()
    venv_bin = project / ".venv" / "bin"
    venv_bin.mkdir(parents=True, exist_ok=True)
    link = venv_bin / "python"
    if not link.exists():
        link.symlink_to(sys.executable)
        config = Path(sys.prefix) / "pyvenv.cfg"
        if config.is_file():
            shutil.copy2(config, project / ".venv")
            (project / ".venv/lib").symlink_to(Path(sys.prefix) / "lib")


def merge_payload(number: object = 1, *, tool: str = "mcp__github__merge_pull_request", **extra: object) -> str:
    import json

    tool_input: dict[str, object] = {"owner": "otl-labs", "repo": "ontheloop", **extra}
    if number is not None:
        tool_input["pullNumber"] = number
    return json.dumps({"tool_name": tool, "tool_input": tool_input})


def run_shim(project: Path, payload: str, *, cwd: Path, extra_env: dict[str, str] | None = None, timeout: int = 90):
    env = {**os.environ, **_ENV, "CLAUDE_PROJECT_DIR": str(project), **(extra_env or {})}
    return subprocess.run(
        ["bash", str(project / ".claude/hooks/merge_gate.sh")],
        input=payload,
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


# Scout-input predicate fixtures (rec-5654): a repo with a minimal fingerprintable tree on main, a pr branch from it.
SCOUT_DECISIONS = "## Decision 217: Title (Decided)\n\nbody one\n\n## Decision 229: Other (Decided)\n\nbody two\n"
SCOUT_PLAN: dict[str, Any] = {
    "schema_version": 7,
    "slug": "demo",
    "intent": "Build the thing",
    "plan_type": "IMPLEMENTATION",
    "verification_tier": "V2",
    "phase": "T4.32",
    "scope": [{"file": "src/a.py", "action": "Create", "purpose": "p"}],
    "cites": ["dec:217"],
    "amends": [],
    "introduces": [],
    "closes_criteria": [],
    "gate_rounds": [],
}
SCOUT_ROADMAP = {
    "document": {"id": "R", "version": 1, "status": "ratified", "filed_via": "ops_decisions:dec-108"},
    "tier_items": [{"id": "T4.32", "tier": "T4", "name": "verdicts", "status": "in_progress", "intent": "i"}],
}


def scout_plan_text(slug: str = "demo", **overrides: Any) -> str:
    plan = copy.deepcopy(SCOUT_PLAN)
    plan.update(slug=slug, **overrides)
    return yaml.safe_dump(plan, sort_keys=False)


def scout_write(repo: Path, rel: str, content: str | bytes) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def scout_commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def scout_make_repo(tmp_path: Path, roles_text: str | None = None) -> Path:
    """A repo on branch main holding the scout-input tree; branch pr is created from it by scout_pr_branch()."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    scout_write(repo, "docs/DECISIONS.md", SCOUT_DECISIONS)
    scout_write(repo, "docs/ROADMAP-PLATFORM.yaml", yaml.safe_dump(SCOUT_ROADMAP))
    scout_write(repo, "docs/contracts/north-star.yaml", "stars\n")
    scout_write(repo, "src/a.py", "x = 1\n")
    write_layout(repo, roles_text)
    scout_commit(repo, "base")
    return repo


def scout_pr_branch(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "pr")


def scout_on_main(repo: Path) -> None:
    git(repo, "checkout", "-q", "main")


def scout_merge_base(repo: Path) -> str:
    return git(repo, "merge-base", "main", "pr")


def scout_merge_base_of(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD")
