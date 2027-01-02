#!/usr/bin/env bash
# Run in today's production account, which manages the first Organization: sit_release.sh out|back
# out moves SIT from the sit OU to that Organization's root, where no policy denies leaving; back undoes it. No policy changes.
set -o pipefail
umask 077
case "$1" in out | back) ;; *) echo BLOCK_NOT_FILLED; exit 1 ;; esac
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_first_organization_account || exit 1
ask() { aws organizations "$@" --output text 2>> "$SITTING_LOG"; }
SIT=$(ask list-accounts --query "Accounts[?Name=='SIT'].Id")
TOP=$(ask list-roots --query 'Roots[0].Id')
OU=$(ask list-organizational-units-for-parent --parent-id "$TOP" --query "OrganizationalUnits[?Name=='sit'].Id")
[ "$(wc -w <<< "$SIT")" = 1 ] && [ -n "$TOP" ] && [ "$(wc -w <<< "$OU")" = 1 ] || { echo SIT_NOT_FOUND; exit 1; }
[ "$(ask list-policies-for-target --target-id "$TOP" --filter SERVICE_CONTROL_POLICY --query 'Policies[].Name')" = FullAWSAccess ] ||
  { echo ROOT_POLICIES_DIFFER; exit 1; }
[ "$1" = out ] && { FROM="$OU"; TO="$TOP"; } || { FROM="$TOP"; TO="$OU"; }
if [ "$(ask list-parents --child-id "$SIT" --query 'Parents[0].Id')" = "$FROM" ]; then
  ask move-account --account-id "$SIT" --source-parent-id "$FROM" --destination-parent-id "$TO" || { echo MOVE_FAILED; exit 1; }
fi
case "$(ask list-parents --child-id "$SIT" --query 'Parents[0].Id')" in
  "$TOP") echo 'SIT_PARENT root' ;;
  "$OU") echo 'SIT_PARENT sit' ;;
  *) echo 'SIT_PARENT unreadable'; exit 1 ;;
esac
