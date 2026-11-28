"""Read-only dual-run comparison tool (T4.28 c5, rec-5710): no writer import, no file write, no network write."""

from scripts.personas.dual_run.__main__ import main, run
from scripts.personas.dual_run.count import count_window
from scripts.personas.dual_run.judge import judge
from scripts.personas.dual_run.readback import pair_window, read_back
from scripts.personas.dual_run.records import load_records
from scripts.personas.dual_run.registration import load_registration

__all__ = ["count_window", "judge", "load_records", "load_registration", "main", "pair_window", "read_back", "run"]
