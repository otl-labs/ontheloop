#!/usr/bin/env bash
# Print the deterministic apply guard's verdict on a plan as one step output line.
# Usage: guard_verdict.sh <plan.json>. Guard exit 0 prints verdict=PASS and exit 2 prints verdict=BLOCKED. Any other
# exit is an internal error: nothing is printed on stdout and this script exits 1, so no page is written for the plan.
# The guard's own output goes to $RUNNER_TEMP/guard.log, never to the log of the job.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
rc=0
python3 -I "$HERE/../terraform_apply_guard.py" "$1" >"${RUNNER_TEMP:-/tmp}/guard.log" 2>&1 || rc=$?
case "$rc" in
0) echo "verdict=PASS" ;;
2) echo "verdict=BLOCKED" ;;
*)
  echo "guard_verdict: the guard ended with an internal error" >&2
  exit 1
  ;;
esac
