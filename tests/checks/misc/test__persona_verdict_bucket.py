"""_persona_verdict_bucket: the data-lake bucket form fails closed and is refused outside the run jobs."""

from __future__ import annotations

from pathlib import Path

from scripts.checks import _common
from scripts.checks.misc import _persona_verdict_bucket as b
from scripts.checks.misc._persona_verdict_container import BUCKET_TOKEN, VERDICT

LIVE = Path(_common.ROOT)


def _root(tmp_path: Path, text: bytes | None) -> Path:
    if text is not None:
        (tmp_path / b.REGISTRY).parent.mkdir(parents=True)
        (tmp_path / b.REGISTRY).write_bytes(text)
    return tmp_path


def test_bucket_value_fails_closed(tmp_path: Path) -> None:
    value, problems = b.bucket_value(LIVE)
    assert problems == [] and value
    bad = {
        "absent": None,
        "non-utf8": b"\xff\xfe\x00",
        "no-local": b'locals {\n  other = "x"\n}\n',
        "dotted": b'locals {\n  data_lake_bucket_name = "a.b"\n}\n',
        "upper": b'locals {\n  data_lake_bucket_name = "Agent"\n}\n',
    }
    for name, text in bad.items():
        got, found = b.bucket_value(_root(tmp_path / name, text))
        assert got is None and len(found) == 1, name


def _data(extra_row: dict[str, list[str]], **lists: list[str]) -> dict:
    jobs = {"run": [], "run-fallback": [], "smoke": [], "refusal": [], "post": []}
    jobs.update(extra_row)
    return {"jobs": {VERDICT: jobs}, "wildcard_residuals": [], "filter_supplied": [], **lists}


def test_bucket_token_refused_outside_run_jobs() -> None:
    host = BUCKET_TOKEN + ".s3.{aws_region}.amazonaws.com:443"
    literal = "agent-platform-data-lake.s3.{aws_region}.amazonaws.com:443"
    assert b.token_placement_problems(_data({"run": [host], "run-fallback": [host]}), "agent-platform-data-lake") == []
    for job in ("smoke", "refusal", "post"):
        assert b.token_placement_problems(_data({job: [host]}), None), job
        assert b.token_placement_problems(_data({job: [literal]}), "agent-platform-data-lake"), job
    assert b.token_placement_problems(_data({}, wildcard_residuals=[host]), None)
    assert b.token_placement_problems(_data({}, filter_supplied=[literal]), "agent-platform-data-lake")


def test_filter_bucket_label_maps_only_an_equal_leading_label() -> None:
    assert b.filter_bucket_label("bk.s3.x.amazonaws.com:443", "bk") == BUCKET_TOKEN + ".s3.x.amazonaws.com:443"
    assert b.filter_bucket_label("bk2.s3.x.amazonaws.com:443", "bk") == "bk2.s3.x.amazonaws.com:443"
    assert b.filter_bucket_label("x.bk.s3.x.amazonaws.com:443", "bk") == "x.bk.s3.x.amazonaws.com:443"
    assert b.filter_bucket_label("bk.s3.x.amazonaws.com:443", None) == "bk.s3.x.amazonaws.com:443"
