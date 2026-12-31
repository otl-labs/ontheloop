#!/usr/bin/env bash
# Print a Terraform plan's reviewer digest (names, never values) as a job summary section for the approver.
# Usage: show_plan_names.sh <root module dir holding plan.json>. Always exits 0: a digest that cannot be built or that
# fails the redaction check is replaced by a fixed line telling the approver not to approve unseen.
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
echo "## The plan that waits for approval"
echo
if DIGEST=$(python3 -I "$HERE/terraform_plan_digest.py" --literals-from "$1" "$1/plan.json" 2>/dev/null) &&
  printf '%s' "$DIGEST" |
  bash "$HERE/trusted_plan_env.sh" --scrub-only -- python3 -I "$HERE/redaction_check.py" assert-clean >&2; then
  printf '```\n%s\n```\n' "$DIGEST"
else
  echo "This plan could not be shown safely. Reject it, and make the change smaller or fix the digest."
fi
exit 0
