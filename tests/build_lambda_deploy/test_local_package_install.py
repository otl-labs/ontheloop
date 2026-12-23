"""Every Lambda install sends the zip this process built and checks the hash Lambda returns (rec-6661)."""

import argparse
import base64
import hashlib
import json
import types
from pathlib import Path
from unittest.mock import patch

import pytest

import scripts.build_lambda as bl
import scripts.build_lambda_deploy as bd
import scripts.build_lambda_packaging as packaging

pytestmark = pytest.mark.unit

_LEGS = {
    "deploy-serving": (
        "agent-platform-ducklake-writer",
        "agent-platform-ducklake-reader",
        "agent-platform-ducklake-catalog-dr",
    ),
    "deploy-telemetry-twin": ("agent-platform-ducklake-telemetry-writer-smoke",),
    "deploy-telemetry": ("agent-platform-ducklake-telemetry-writer", "agent-platform-ducklake-telemetry-reader"),
}


def _sha(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode()


class _FakeAws:
    """Answers update-function-code as Lambda does, with the hash of the bytes it was sent."""

    def __init__(self, code_sha256: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.sent: dict[str, bytes] = {}
        self.records: dict[str, dict] = {}
        self._code_sha256 = code_sha256

    def __call__(self, cmd: list[str], **kw) -> types.SimpleNamespace:
        self.calls.append(cmd)
        stdout = ""
        if cmd[:3] == ["aws", "lambda", "update-function-code"]:
            data = Path(cmd[cmd.index("--zip-file") + 1].removeprefix("fileb://")).read_bytes()
            self.sent[cmd[cmd.index("--function-name") + 1]] = data
            stdout = json.dumps({"CodeSha256": self._code_sha256 or _sha(data)})
        elif cmd[:4] == ["aws", "s3", "cp", "-"]:
            record = json.loads(kw["input"])
            self.records[record["function"]] = record
        return types.SimpleNamespace(returncode=0, stdout=stdout, stderr="")


@pytest.mark.parametrize("leg", sorted(_LEGS))
def test_every_install_sends_the_locally_built_bytes(leg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(packaging, "OUTPUT_DIR", tmp_path)
    args = argparse.Namespace(
        skip_upload=False,
        bucket="b",
        profile="",
        region="eu-west-2",
        deploy=True,
        ducklake_only=True,
        ducklake_functions=",".join(_LEGS[leg]),
        ducklake_deploy_only=True,
    )
    aws = _FakeAws()
    with patch("scripts.build_lambda.subprocess.run", side_effect=aws):
        bl._run_ducklake_build(args)

    zip_names = bd.ducklake_deploy_map(set(_LEGS[leg]))
    assert set(aws.sent) == set(aws.records) == set(_LEGS[leg])
    lines = set()
    for function, data in aws.sent.items():
        assert data == (tmp_path / zip_names[function]).read_bytes()
        assert aws.records[function]["code_sha256"] == _sha(data)
        lines.add(f"  OK {function} runs the package built here (CodeSha256 {_sha(data)})")
    assert lines <= set(capsys.readouterr().out.splitlines())
    assert {f.name for f in tmp_path.iterdir()} == set(zip_names.values())
    assert not any("lambda-packages/" in token or token.startswith("--s3-") for cmd in aws.calls for token in cmd)


def test_a_different_returned_hash_writes_no_deploy_record(tmp_path):
    package = tmp_path / "data-pipeline.zip"
    package.write_bytes(b"built here")
    aws = _FakeAws(code_sha256=_sha(b"something else"))
    with patch("scripts.build_lambda.subprocess.run", side_effect=aws), pytest.raises(SystemExit) as exc_info:
        bd.update_lambda_functions("b", "", "eu-west-2", packages={package.name: package})
    assert exc_info.value.code == 1
    assert aws.records == {}


def test_a_missing_package_installs_nothing(tmp_path):
    writer = tmp_path / "ducklake-writer.zip"
    writer.write_bytes(b"w")
    aws = _FakeAws()
    with patch("scripts.build_lambda.subprocess.run", side_effect=aws), pytest.raises(ValueError, match="ducklake-reader.zip"):
        bd.update_lambda_functions(
            "b",
            "",
            "eu-west-2",
            packages={writer.name: writer},
            only_ducklake=True,
            only_functions={"agent-platform-ducklake-writer", "agent-platform-ducklake-reader"},
        )
    assert aws.calls == []
