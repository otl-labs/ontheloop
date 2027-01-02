"""What config/config.personal.yaml holds."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from scripts.ci_rca.evidence import _resolve_bucket

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def test_personal_config_holds_only_keys_a_reader_reads() -> None:
    readers = {
        "aws.s3_agent_logs_bucket": ("scripts/ci_rca/evidence/__init__.py", '.get("aws", {}).get("s3_agent_logs_bucket", "")')
    }
    data = yaml.safe_load((ROOT / "config" / "config.personal.yaml").read_text(encoding="utf-8"))
    leaves = {f"{top}.{key}" for top, body in data.items() for key in (body if isinstance(body, dict) else {"": 0})}
    assert leaves == set(readers)
    for reader, read in readers.values():
        assert read in (ROOT / reader).read_text(encoding="utf-8")


def test_the_bucket_comes_from_the_personal_config_without_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("S3_LOG_BUCKET", raising=False)
    data = yaml.safe_load((ROOT / "config" / "config.personal.yaml").read_text(encoding="utf-8"))
    assert _resolve_bucket() == data["aws"]["s3_agent_logs_bucket"] != ""
