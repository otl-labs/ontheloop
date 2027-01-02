#!/usr/bin/env bash
# Run in SIT as AccountAdmin, after the Organization's trail covers SIT: reads the trail here, then asks to START its logging.
# It already logs, so the call would change nothing if AWS allowed it; AWS must refuse it. Never probe with a stop or a delete.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_sit_account AccountAdmin || exit 1
REPO=$(cd "$HERE/../../.." && pwd)
REGION=$(python3 -I "$REPO/scripts/settings/read_setting.py" "$REPO/ontheloop/project.yaml" clouds.aws.region 2>> "$SITTING_LOG")
[ -n "$REGION" ] || { echo REGION_ABSENT; exit 1; }
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
TRAIL="arn:aws:cloudtrail:$REGION:$MASTER:trail/agent-platform-org-security-trail"
echo "SIT_LOGGING $(aws cloudtrail get-trail-status --name "$TRAIL" --query IsLogging --output text 2>> "$SITTING_LOG")"
echo "PROBE_AT $(date -u +%Y-%m-%dT%H:%M:%SZ)"
if ANSWER=$(aws cloudtrail start-logging --name "$TRAIL" 2>&1); then
  echo CHANGE_ALLOWED
  exit 1
fi
printf '%s\n' "$ANSWER" >> "$SITTING_LOG"
echo "CHANGE_REFUSED $(printf '%s' "$ANSWER" | sed -n 's/.*An error occurred (\([A-Za-z.]*\)).*/\1/p' | head -1)"
