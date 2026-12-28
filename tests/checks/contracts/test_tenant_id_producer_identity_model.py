"""rec-4207's acceptance: the producer identity model is recorded where the identity contract reads it (Decision 230)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.fixtures.contract_comments import comment_above

pytestmark = pytest.mark.unit

_CONTRACTS = Path(__file__).resolve().parents[3] / "docs" / "contracts"


def test_producer_identity_model_is_recorded() -> None:
    tenant_text = (_CONTRACTS / "tenant-id.yaml").read_text(encoding="utf-8")
    tenant = yaml.safe_load(tenant_text)
    assert "docs/contracts/telemetry-writer-principals.yaml" in comment_above(tenant_text, "governance_notes")
    note = " ".join(tenant["governance_notes"].split())
    for needle in ("Producer identity model", "signed caller's account", "house tenant", "registers each identity"):
        assert needle in note, needle
    registry_text = (_CONTRACTS / "telemetry-writer-principals.yaml").read_text(encoding="utf-8")
    ours = comment_above(registry_text, "tenant_scope")
    for needle in (
        "rec-4207",
        "house tenant",
        "never a direct invoke",
        "Decision 255",
        "main alone (rec-4480)",
        "github_ci_branch",
    ):
        assert needle in ours, needle
    assert any(entry["date"] == "2026-10-19" and entry["semantic_break"] is False for entry in tenant["amendment_log"])

    writer = yaml.safe_load((_CONTRACTS / "ducklake_telemetry_writer.yaml").read_text(encoding="utf-8"))
    assert writer["contract"]["governance"]["principal_classes"] == [
        "github_ci_branch",
        "PlatformDev",
        "agent-platform-session",
        "github_ci_persona_verdict",
    ]
    registry = yaml.safe_load(registry_text)
    assert "rec-4420" in comment_above(registry_text, "contract") and registry["tenant_scope"] == "caller_account"
    assert list(registry["classes"]) == writer["contract"]["governance"]["principal_classes"]
