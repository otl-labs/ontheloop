"""rec-3096: the LIKELY RESOLVED command names its closure verdict and approval reference."""

from __future__ import annotations

import pytest

from scripts.preflight.ci_rca_signals import print_ci_rca_recs


def test_likely_resolved_command_names_closure_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    rec = {"id": "rec-9", "title": "t", "priority": "High", "created_timestamp": "2026-12-01"}
    print_ci_rca_recs([rec], {"likely_resolved": [rec], "unresolved": []})
    out = capsys.readouterr().out
    assert "--update-rec rec-9" in out
    assert "--closure-verdict satisfied" in out and "--closure-approval-ref" in out
