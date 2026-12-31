#!/usr/bin/env bash
# Print value=<sha> naming the content-addressed Lambda packages of this apply run (Decision 154), as a step output line.
# A push run answers with the merged pull request's head sha, any other run with its own commit. Env: GH_TOKEN, REPO, SHA.
set -euo pipefail

if [ "$GITHUB_EVENT_NAME" = "push" ]; then
  VALUE=$(gh api "repos/${REPO}/commits/${SHA}/pulls" --jq '.[0].head.sha' 2>/dev/null || echo "")
  if [ -z "$VALUE" ] || [ "$VALUE" = "null" ]; then
    echo "::error::No originating PR resolved for ${SHA}; cannot resolve the content-addressed artifact sha (Decision 77 no-TOCTOU)." >&2
    exit 1
  fi
else
  VALUE="$SHA"
fi
echo "value=${VALUE}"
