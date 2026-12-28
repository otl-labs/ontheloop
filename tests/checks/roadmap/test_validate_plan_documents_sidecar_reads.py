"""A plan without a working-tree approved-text sidecar costs no sidecar_state lookup (rec-6363)."""

from __future__ import annotations

import importlib


def test_no_sidecar_lookup_for_a_plan_without_a_sidecar(tmp_path, monkeypatch):
    module = importlib.import_module("scripts.checks.roadmap.validate_plan_documents")
    approved_text = importlib.import_module("scripts.roadmap.approved_text")
    (tmp_path / "docs/plans/approved").mkdir(parents=True)
    (tmp_path / approved_text.sidecar_rel("has")).write_text("x: 1\n", encoding="utf-8")
    monkeypatch.setattr(module._common, "ROOT", tmp_path)
    seen: list[str] = []

    def recorder(slug, root, base):
        seen.append(slug)
        return "unchanged"

    monkeypatch.setattr(approved_text, "sidecar_state", recorder)
    assert module._changed_sidecar_digest("has", "base") is None
    assert module._changed_sidecar_digest("lacks", "base") is None
    assert seen == ["has"]
