#!/usr/bin/env bash
# Runs hook_canary.py on the interpreter the guards run on (bin/venv-python); it alone prints the line. Every other
# outcome prints no line and exits 0 or 1, never 2, which would block the prompt.
cat >/dev/null 2>&1 || true
case "${CLAUDE_PROJECT_DIR:-}" in
    /*) ;;
    *)
        echo "hook-canary: skipped: CLAUDE_PROJECT_DIR is unset or not an absolute path" >&2
        exit 0
        ;;
esac
"$CLAUDE_PROJECT_DIR/bin/venv-python" "$CLAUDE_PROJECT_DIR/.claude/hooks/hook_canary.py" </dev/null || exit 1
