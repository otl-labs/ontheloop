#!/usr/bin/env bash
# Print the approval page of a Terraform plan: the guard's verdict, every change by name with the risky ones first, then
# the reviewer digest, which may show a literal the public source already holds and never a protected value.
# Usage, from the repository root: show_plan_names.sh <root module dir> <plan.json> <PASS|BLOCKED>.
# The page depends on these three and on nothing else, so the job that applies the plan builds it again and compares.
# Exit 1 prints no page: the list cannot be built, or the redaction check found a value in it. A digest over its size
# cap is replaced by one fixed line.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
case "${3:-}" in
PASS | BLOCKED) ;;
*)
  echo "show_plan_names: the verdict must be PASS or BLOCKED" >&2
  exit 1
  ;;
esac
LIST=$(python3 -I "$HERE/plan_risk_list.py" "$2")
rc=0
DIGEST=$(python3 -I "$HERE/terraform_plan_digest.py" --literals-from "$1" "$2" 2>/dev/null) || rc=$?
if [ "$rc" -eq 3 ]; then
  DIGEST="The details are too long to show."
elif [ "$rc" -ne 0 ]; then
  echo "show_plan_names: the digest could not be built" >&2
  exit 1
fi
PAGE=$(printf '## The plan that waits for approval\n\nGuard verdict: %s\n\n%s\n\n### Details\n\n```\n%s\n```' "$3" "$LIST" "$DIGEST")
printf '%s' "$PAGE" | bash "$HERE/trusted_plan_env.sh" --scrub-only -- python3 -I "$HERE/redaction_check.py" assert-clean >&2
printf '%s\n' "$PAGE"
