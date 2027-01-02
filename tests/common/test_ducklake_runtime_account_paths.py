"""One DuckLake package runs in either account: the bucket names it knows, and what each check does with them."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts.checks.iam_tf import _account_names
from src.common import ducklake_event_reads as ev
from src.common import ducklake_runtime as rt

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PROD, SIT = "agent-platform-data-lake", "agent-platform-data-lake-sit"
OTHER = (
    "agent-platform-data-lake-dev",
    "agent-platform-data-lake-si",
    "agent-platform-data-lakes",
    "xagent-platform-data-lake",
    "",
)


def test_the_known_buckets_are_the_ones_terraform_names():
    text = (ROOT / "terraform/personal/account_names.tf").read_text(encoding="utf-8")
    named = {_account_names.name_locals(text, env)["data_lake_bucket_name"] for env in _account_names.suffix_map(text)}
    assert set(rt.DATA_LAKE_BUCKETS) == named == {PROD, SIT}
    assert rt.SMOKE_DATA_PATH == f"s3://{PROD}/ducklake-neon-smoke/"


@pytest.mark.parametrize("bucket", [PROD, SIT])
@pytest.mark.parametrize("slash", ["/", ""])
def test_telemetry_pin_accepts_the_bucket_its_own_account_configures(monkeypatch, bucket, slash):
    path = f"s3://{bucket}/ducklake-telemetry{slash}"
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", path)
    assert ev.require_production_pin() == (rt.TELEMETRY_PROD_META_SCHEMA, path)


@pytest.mark.parametrize(
    "path",
    [f"s3://{bucket}/ducklake-telemetry/" for bucket in OTHER]
    + [
        f"s3://{SIT}/{key}"
        for key in ("ducklake/", "ducklake-neon-smoke/", "ducklake-telemetry/x/", "x/ducklake-telemetry/", "")
    ]
    + [f"s3://{SIT}/ducklake-telemetry//"]
    + ["", SIT, f"S3://{SIT}/ducklake-telemetry/", f"https://{SIT}/ducklake-telemetry/"],
)
def test_telemetry_pin_refuses_every_other_path(monkeypatch, path):
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", path)
    with pytest.raises(rt.DuckLakeRuntimeError, match="refused"):
        ev.require_production_pin()


@pytest.mark.parametrize("bucket", [PROD, SIT])
def test_own_data_path_stays_in_the_functions_own_bucket(monkeypatch, bucket):
    monkeypatch.setenv("DUCKLAKE_DATA_PATH", f"s3://{bucket}/ducklake/_canary_rehearsal/")
    assert rt.own_data_path("ducklake-telemetry/") == f"s3://{bucket}/ducklake-telemetry/"


@pytest.mark.parametrize("value", [None, "", PROD, f"https://{PROD}/ducklake/", *(f"s3://{b}/ducklake/" for b in OTHER)])
def test_own_data_path_refuses_an_unset_or_unknown_bucket(monkeypatch, value):
    monkeypatch.delenv("DUCKLAKE_DATA_PATH", raising=False)
    if value is not None:
        monkeypatch.setenv("DUCKLAKE_DATA_PATH", value)
    with pytest.raises(rt.DuckLakeRuntimeError, match="DUCKLAKE_DATA_PATH"):
        rt.own_data_path("ducklake/")


@pytest.mark.parametrize("kwargs", [{}, {"data_path": ""}])
def test_open_connection_without_a_data_path_refuses_before_loading_the_engine(monkeypatch, kwargs):
    monkeypatch.setattr(rt.ducklake_spike, "_require_duckdb", lambda: pytest.fail("the engine was loaded"))
    with pytest.raises(rt.DuckLakeRuntimeError, match="data_path"):
        rt.open_connection(dsn={}, **kwargs)


@pytest.mark.parametrize(
    "module",
    [
        "ducklake_reader/handler",
        "ducklake_writer/handler",
        "ducklake_writer/smoke_actions",
        "ducklake_maintenance_smoke/handler",
    ],
)
def test_a_function_told_no_data_path_imports_with_none(monkeypatch, module):
    monkeypatch.delenv("DUCKLAKE_DATA_PATH", raising=False)
    spec = importlib.util.spec_from_file_location("_fresh_module", ROOT / "src" / "lambdas" / f"{module}.py")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.DATA_PATH == ""


def test_the_ops_handlers_open_through_their_own_opener_without_naming_a_path(monkeypatch):
    from src.lambdas.ducklake_reader import handler as reader
    from src.lambdas.ducklake_writer import handler as writer

    path = f"s3://{SIT}/ducklake/"
    for handler, get in ((reader, "_warm_reader_connection"), (writer, "_warm_writer_connection")):
        opened = []
        monkeypatch.setattr(handler, "DATA_PATH", path)
        monkeypatch.setattr(rt, "fetch_dsn", lambda **_: {})
        monkeypatch.setattr(rt, "open_connection", lambda **kw: opened.append(kw["data_path"]) or MagicMock())
        getattr(handler, get)(force_reopen=True)
        assert opened == [path]
    rt.reset_warm_connection()


@pytest.mark.parametrize("smoke", [True, False])
def test_the_unedited_content_reader_answers_in_prod_as_before(monkeypatch, smoke):
    from src.lambdas.ducklake_telemetry_content_reader import handler as content

    prefix = "ducklake-neon-smoke/" if smoke else "ducklake-telemetry/"
    monkeypatch.setenv("TELEMETRY_META_SCHEMA", rt.SMOKE_META_SCHEMA if smoke else rt.TELEMETRY_PROD_META_SCHEMA)
    monkeypatch.setenv("TELEMETRY_DATA_PATH", f"s3://{PROD}/{prefix}")
    assert content._describe()["catalog"]["data_path_is_smoke"] is smoke
    if smoke:
        with pytest.raises(rt.DuckLakeRuntimeError, match="refused"):
            content.ev.require_production_pin()
    else:
        assert content.ev.require_production_pin() == (rt.TELEMETRY_PROD_META_SCHEMA, f"s3://{PROD}/{prefix}")


@pytest.mark.parametrize("name", ["ducklake_telemetry_reader", "ducklake_telemetry_writer"])
@pytest.mark.parametrize("bucket", [PROD, SIT])
def test_a_smoke_path_is_smoke_in_either_account(name, bucket):
    handler = __import__(f"src.lambdas.{name}.handler", fromlist=["handler"])
    assert handler._is_smoke(f"s3://{bucket}/ducklake-neon-smoke/") is True
    assert handler._is_smoke(f"s3://{bucket}/ducklake-telemetry/") is False


@pytest.mark.parametrize("own, other", [(PROD, SIT), (SIT, PROD)])
def test_provisioning_refuses_the_other_accounts_bucket(monkeypatch, own, other):
    from src.lambdas.ducklake_maintenance import catalog_actions as ca

    monkeypatch.setenv("DUCKLAKE_DATA_PATH", f"s3://{own}/ducklake/")
    monkeypatch.setattr(ca, "_provision", lambda schema, path: {"path": path})
    event = {"meta_schema": "ducklake_telemetry", "confirm": "ducklake_telemetry"}
    own_path = f"s3://{own}/ducklake-telemetry/"
    assert ca.action_provision_telemetry_catalog({**event, "data_path": own_path}, None) == {"path": own_path}
    with pytest.raises(rt.DuckLakeRuntimeError, match="data_path"):
        ca.action_provision_telemetry_catalog({**event, "data_path": f"s3://{other}/ducklake-telemetry/"}, None)


@pytest.mark.parametrize("bucket", [PROD, SIT])
def test_the_provisioned_logins_attach_stays_in_the_functions_own_bucket(monkeypatch, bucket):
    from src.lambdas.ducklake_maintenance import catalog_logins, login_actions

    monkeypatch.setenv("DUCKLAKE_DATA_PATH", f"s3://{bucket}/ducklake/")
    opened = []
    monkeypatch.setattr(login_actions.rt, "open_connection", lambda **kw: opened.append(kw["data_path"]) or MagicMock())
    for login in catalog_logins.LOGINS.values():
        assert login_actions._read_only_attach(login, {}) == {"read_only_attach": "accepted"}
    assert set(opened) == {f"s3://{bucket}/ducklake-neon-smoke/", f"s3://{bucket}/ducklake-telemetry/"}
    monkeypatch.delenv("DUCKLAKE_DATA_PATH")
    assert login_actions._read_only_attach(login, {})["read_only_attach"] == "refused"


@pytest.mark.parametrize("bucket", [PROD, SIT])
def test_the_restore_drill_and_rehearsal_stay_in_the_functions_own_bucket(monkeypatch, bucket):
    from src.lambdas.ducklake_maintenance import handler
    from src.lambdas.ducklake_maintenance import restore_rehearsal_actions as rehearsal

    monkeypatch.setenv("DUCKLAKE_DATA_PATH", f"s3://{bucket}/ducklake/")
    opened = []

    def _open(**kw):
        opened.append(kw["data_path"])
        raise RuntimeError("opened")

    monkeypatch.setattr(rt, "fetch_dsn", lambda **_: {})
    monkeypatch.setattr(rt, "open_connection", _open)
    monkeypatch.setattr(handler, "_drop_meta_schema", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="opened"):
        handler.action_restore_drill({}, None)
    with pytest.raises(RuntimeError, match="opened"):
        rehearsal._step_prod_checksum({"snapshot_id": 1})
    assert opened == [f"s3://{bucket}/ducklake/_restore_drill/", f"s3://{bucket}/ducklake/"]

    prefix = rehearsal.scratch_prefix("run_1")
    assert prefix == f"s3://{bucket}/ducklake-neon-smoke/restore-rehearsal/run_1/"
    s3 = MagicMock()
    s3.get_paginator.return_value.paginate.return_value = [{"Contents": [{"Key": "k"}]}]
    monkeypatch.setitem(sys.modules, "boto3", MagicMock(client=lambda _: s3))
    rehearsal._scratch_keys(prefix)
    assert rehearsal._step_teardown_scratch(prefix) == {"deleted_objects": 1}
    listed = [call.kwargs for call in s3.get_paginator.return_value.paginate.call_args_list]
    assert listed == [{"Bucket": bucket, "Prefix": "ducklake-neon-smoke/restore-rehearsal/run_1/"}] * 2
    assert s3.delete_objects.call_args.kwargs["Bucket"] == bucket


def _literal_or_prod_constant_uses(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and PROD in node.value and id(node) not in docs:
            out.append(node.value)
        name = getattr(node, "attr", None) or getattr(node, "id", None) or getattr(node, "name", None)
        if name in ("SMOKE_DATA_PATH", "TELEMETRY_PROD_DATA_PATH"):
            out.append(name)
    return out


def test_no_other_module_under_src_names_prods_bucket():
    found = {
        path.relative_to(ROOT).as_posix(): sorted(uses)
        for path in sorted((ROOT / "src").rglob("*.py"))
        if (uses := _literal_or_prod_constant_uses(path))
    }
    assert found == {
        "src/common/ducklake_runtime.py": ["SMOKE_DATA_PATH", "TELEMETRY_PROD_DATA_PATH", PROD, SIT],
        "src/common/ducklake_spike.py": ["s3://agent-platform-data-lake/ducklake-spike/"],
        "src/lambdas/ducklake_telemetry_content_reader/handler.py": ["SMOKE_DATA_PATH"],
    }
