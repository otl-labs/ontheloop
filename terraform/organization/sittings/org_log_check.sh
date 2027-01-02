#!/usr/bin/env bash
# Read-only, run in the OrganizationAdmin role session about 15 minutes after sit_log_probe.sh:
#   org_log_check.sh <PROBE_AT>   (the time that script printed)
set -o pipefail
umask 077
[[ "$1" =~ ^20[0-9-]{8}T[0-9:]{8}Z$ ]] && SINCE=$(date -u -d "$1" +%s 2> /dev/null) || { echo BLOCK_NOT_FILLED; exit 1; }
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1
read_sit_id || exit 1
[ -n "$SIT_ID" ] || { echo SIT_NOT_A_MEMBER; exit 1; }
ORG_ID=$(aws organizations describe-organization --query Organization.Id --output text 2>> "$SITTING_LOG")
echo "TRAIL_FOR_ORGANIZATION $(aws cloudtrail get-trail --name agent-platform-org-security-trail --query Trail.IsOrganizationTrail --output text 2>> "$SITTING_LOG")"
echo "DELIVERY_ERRORS $(aws cloudtrail get-trail-status --name agent-platform-org-security-trail \
  --query '[LatestDeliveryError,LatestCloudWatchLogsDeliveryError]' --output text 2>> "$SITTING_LOG")"
DAY="${1:0:4}/${1:5:2}/${1:8:2}"
echo "SIT_FILES $(aws s3api list-objects-v2 --no-paginate --bucket "agent-platform-org-security-trail-$ACCOUNT-$REGION" \
  --prefix "AWSLogs/$ORG_ID/$SIT_ID/CloudTrail/$REGION/$DAY/" --query KeyCount --output text 2>> "$SITTING_LOG")"
# As JSON: with text output the CLI counts each page on its own line.
echo "SIT_PROBE_LOGGED $(aws logs filter-log-events --log-group-name agent-platform-org-security-cloudtrail \
  --start-time "${SINCE}000" --query 'length(events)' --output json --filter-pattern \
  "{ (\$.recipientAccountId = \"$SIT_ID\") && (\$.eventName = \"StartLogging\") && (\$.errorCode = \"*\") }" 2>> "$SITTING_LOG")"
