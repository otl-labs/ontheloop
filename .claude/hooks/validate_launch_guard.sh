#!/usr/bin/env bash
# Fail-closed shim for validate_launch_guard.py (protected_action_gate.sh pattern; rec-5695, Decision 203). A hook
# timeout and any exit other than 0 and 2 are non-blocking to the harness, so this shim maps a timeout or interpreter
# failure to a refusal for a payload that looks like a full-tier scripts.validate launch, and to an allow otherwise.
# No `set -e`, no `set -u`: a bare failure must reach the mapping below. Deny-only: it never prints a decision.

PAYLOAD="$(cat)"

# HB-1 (src/turn_capture/markers.py): every exit 2 ends with the marker line; exit 0 prints none.
trap 'rc=$?; [ "$rc" -eq 2 ] && echo "HOOK-BLOCK v1 hook=validate_launch_guard" >&2; exit $rc' EXIT

case "$PAYLOAD" in
    *scripts.validate* | *scripts/validate.py*) ;;
    *) exit 0 ;;
esac

REMEDY="Launch the full tier as its own Bash call with run_in_background: true and timeout: 7200000 from the top-level session, with no &, nohup, setsid or disown; say it started and end the turn (AGENTS.md, tracked-launch rule)."
EXEMPT_RE='(^|[^A-Za-z0-9_-])--(pre|terraform-only|verifier-coverage|coverage|update-sloc-budgets)($|[^A-Za-z0-9_-])'

fail() {
    if [[ "$PAYLOAD" =~ $EXEMPT_RE ]]; then
        exit 0
    fi
    echo "validate-launch-guard unavailable ($1): refusing a scripts.validate launch it cannot check" >&2
    echo "$REMEDY" >&2
    exit 2
}

ROOT="${CLAUDE_PROJECT_DIR:-}"
case "$ROOT" in
    /*) ;;
    *)
        fail "CLAUDE_PROJECT_DIR unset"
        ;;
esac

if [ ! -f "$ROOT/.claude/hooks/validate_launch_guard.py" ]; then
    fail "missing adapter"
fi

ERRFILE="$(mktemp 2>/dev/null || echo /tmp/.validate_launch_guard_stderr.$$)"
OUTPUT="$(printf '%s' "$PAYLOAD" | timeout -k 5 20 "$ROOT/bin/venv-python" -I "$ROOT/.claude/hooks/validate_launch_guard.py" 2>"$ERRFILE")"
RC=$?
STDERR="$(cat "$ERRFILE" 2>/dev/null)"
rm -f "$ERRFILE"

if [ "$RC" -eq 0 ]; then
    [ -n "$OUTPUT" ] && printf '%s\n' "$OUTPUT"
    exit 0
elif [ "$RC" -eq 2 ]; then
    [ -n "$STDERR" ] && printf '%s\n' "$STDERR" >&2
    exit 2
fi
fail "exit $RC"
