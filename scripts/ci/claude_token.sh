#!/usr/bin/env bash
# Claude Code token for CI steps that run the Claude CLI.
# Usage: claude_token.sh run -- CMD [ARGS...]
#
# Fetches the token from its SSM parameter, masks it, and exports CLAUDE_CODE_OAUTH_TOKEN for CMD only. The token is
# held in a shell variable and handed to one child process; it is never written to disk, GITHUB_ENV or GITHUB_OUTPUT,
# and never printed.
set -euo pipefail

PARAMETER_NAME="/secret/agent-platform-claude-code-oauth-token"

fetch_token() {
    local value
    if ! value=$(aws ssm get-parameter --name "$PARAMETER_NAME" --with-decryption --query Parameter.Value --output text 2>/dev/null); then
        echo "claude-token: fetch failed (check the parameter and the role's GetParameter grant)" >&2
        return 1
    fi
    if [ -z "$value" ] || [ "$value" = "None" ]; then
        echo "claude-token: parameter is empty" >&2
        return 1
    fi
    printf '%s' "$value"
}

if [ "${1:-}" != "run" ] || [ "${2:-}" != "--" ] || [ $# -lt 3 ]; then
    echo "Usage: claude_token.sh run -- CMD [ARGS...]" >&2
    exit 1
fi
shift 2
token=$(fetch_token) || exit 1
echo "::add-mask::${token}"
CLAUDE_CODE_OAUTH_TOKEN="$token"
export CLAUDE_CODE_OAUTH_TOKEN
unset token
exec "$@"
