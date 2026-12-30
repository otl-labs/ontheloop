"""Runs each planned metric filter pattern against the event fixture with CloudWatch's own test-metric-filter."""

from __future__ import annotations

import json
import subprocess
import sys


def matches(pattern: str, event: dict) -> bool:
    argv = ["aws", "logs", "test-metric-filter", "--filter-pattern", pattern]
    argv += ["--log-event-messages", json.dumps(event), "--output", "json"]
    return bool(json.loads(subprocess.run(argv, check=True, capture_output=True, encoding="utf-8").stdout)["matches"])


def main(fixture: str, plan: str) -> int:
    with open(plan, encoding="utf-8") as handle:
        rows = json.load(handle)["resource_changes"]
    patterns = {r["index"]: r["change"]["after"]["pattern"] for r in rows if r["type"] == "aws_cloudwatch_log_metric_filter"}
    with open(fixture, encoding="utf-8") as handle:
        events = json.load(handle)["events"]
    named = {name for event in events for name in event["must_match"]}
    bad = [
        f"{name} {event['name']}"
        for event in events
        for name, pattern in patterns.items()
        if matches(pattern, event["event"]) != (name in event["must_match"])
    ]
    if bad or set(patterns) != named:
        print("MISMATCH", bad, sorted(named ^ set(patterns)))
        return 1
    print(f"FILTERS OK {len(patterns)} patterns x {len(events)} events")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
