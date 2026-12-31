#!/usr/bin/env bash
# Read-only, run in the SIT account as AccountAdmin, switched to from the new management account: the way in works.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_sit_account AccountAdmin || exit 1
[ "$MASTER" = "$(trusted_account)" ] && echo 'MANAGED_BY new' || echo 'MANAGED_BY first'
echo "WAY_IN $(aws iam list-attached-role-policies --role-name AccountAdmin --query 'AttachedPolicies[].PolicyName' --output text 2>> "$SITTING_LOG")"
old_way
