"""rec-6732: rejoin lives below the import boundary, so the portal side never reaches the trailer CLI."""

from __future__ import annotations

from pathlib import Path

from scripts import rec_trailer_acceptance, rec_trailer_acceptance_junit
from scripts.ops_portal import trailer_rejoin, trailer_run_verdict


def test_both_closers_use_the_one_rejoin() -> None:
    assert rec_trailer_acceptance.rejoin is trailer_rejoin.rejoin
    assert trailer_run_verdict.trailer_rejoin is trailer_rejoin
    assert not hasattr(trailer_run_verdict, "rec_trailer_acceptance")
    assert rec_trailer_acceptance_junit.ROUTE_JUNIT is trailer_rejoin.ROUTE_JUNIT
    assert "ROUTE_JUNIT =" not in Path(rec_trailer_acceptance_junit.__file__).read_text(encoding="utf-8")
