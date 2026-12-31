"""The file router stays within the headroom its graduated record pins (rec-7988)."""

from pathlib import Path

from scripts.checks.structural._classify import effective_lines

ROUTER = Path(__file__).resolve().parents[3] / "docs" / "contracts" / "file-router.yaml"

# The pin of ontheloop-file-router-registration, which only the full tier re-runs.
PIN = 490


def test_file_router_stays_within_the_graduated_headroom() -> None:
    lines = effective_lines(ROUTER.read_text(encoding="utf-8"))
    assert lines <= PIN, f"file-router.yaml is {lines} effective lines, over its {PIN} pin: compact it, do not raise the pin"
