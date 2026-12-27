"""rec-6362: after a job-level re-run, post reads the results of the attempt that last ran the uploading job, or none."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/persona-verdict.yml"
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
UPLOADS = {"run": "Upload verdict results", "run-fallback": "Upload fallback verdict results"}
DOWNLOADS = {"run": "Download verdict results", "run-fallback": "Download fallback verdict results"}


def _name(job: str, step: str) -> str:
    (found,) = [s for s in JOBS[job]["steps"] if s.get("name") == step]
    return str(found["with"]["name"])


def _render(text: str, values: dict[str, str]) -> str:
    """GitHub's substitution for the plain references these fields use; a reference with no value reads empty."""
    return re.sub(r"\$\{\{\s*([\w.-]+)\s*\}\}", lambda m: values.get(m.group(1), ""), text)


class Run:
    """One workflow run: the artifacts and job outputs GitHub keeps across job-level re-runs."""

    def __init__(self) -> None:
        self.artifacts: list[tuple[int, str, str]] = []
        self.outputs: dict[str, dict[str, str]] = {}

    def job(self, job: str, attempt: int, artifact_id: int | None) -> None:
        """The job ran in this attempt; artifact_id None means it stopped before its upload."""
        context = {"github.run_attempt": str(attempt)}
        self.outputs[job] = {k: _render(str(v), context) for k, v in (JOBS[job].get("outputs") or {}).items()}
        if artifact_id is not None:
            self.artifacts.append((artifact_id, _render(_name(job, UPLOADS[job]), context), f"{job} attempt {attempt}"))

    def skipped(self, job: str) -> None:
        self.outputs[job] = {}

    def post_reads(self, job: str) -> str | None:
        """What actions/download-artifact gives post: the highest id among the artifacts of exactly that name."""
        values = {f"needs.{j}.outputs.{k}": v for j, outs in self.outputs.items() for k, v in outs.items()}
        wanted = _render(_name("post", DOWNLOADS[job]), values)
        assert wanted, "an empty name downloads every artifact"
        return max(((i, body) for i, name, body in self.artifacts if name == wanted), default=(0, None))[1]


@pytest.mark.parametrize("job", ["run", "run-fallback"])
def test_post_job_downloads_only_the_current_attempts_results(job: str) -> None:
    run = Run()
    run.job(job, 1, 17599340655)
    assert run.post_reads(job) == f"{job} attempt 1"
    run.job(job, 2, 17599299841)
    assert run.post_reads(job) == f"{job} attempt 2", "ids are not ordered by attempt (run 51178363450)"
    run.job(job, 3, None)
    assert run.post_reads(job) is None, "a stopped attempt has no result"


def test_a_re_run_of_post_alone_still_reads_the_verdict_the_run_job_produced() -> None:
    run = Run()
    run.job("run", 1, 10)
    run.skipped("run-fallback")
    assert run.post_reads("run") == "run attempt 1" and run.post_reads("run-fallback") is None


def test_an_earlier_fallback_verdict_is_not_read_once_the_fallback_is_skipped() -> None:
    run = Run()
    run.job("run", 1, 10)
    run.job("run-fallback", 1, 11)
    run.job("run", 2, 12)
    run.skipped("run-fallback")
    assert run.post_reads("run") == "run attempt 2" and run.post_reads("run-fallback") is None
