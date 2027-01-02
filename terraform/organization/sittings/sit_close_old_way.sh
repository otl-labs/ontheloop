#!/usr/bin/env bash
# Run last, in the SIT account as AccountAdmin: deletes OrganizationAccountAccessRole, which trusts the first Organization's
# account. Refuses until SIT is a member of the Organization that AccountAdmin's trust names.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_sit_account AccountAdmin || exit 1
[ "$MASTER" = "$(trusted_account)" ] || { echo NOT_MOVED_YET; exit 1; }
OLD=(--role-name OrganizationAccountAccessRole)
ask() { aws iam "$@" --output text 2>> "$SITTING_LOG"; }
if [ "$(old_way)" = 'OLD_WAY present' ]; then
  for arn in $(ask list-attached-role-policies "${OLD[@]}" --query 'AttachedPolicies[].PolicyArn'); do
    ask detach-role-policy "${OLD[@]}" --policy-arn "$arn"
  done
  for name in $(ask list-role-policies "${OLD[@]}" --query 'PolicyNames[]'); do
    ask delete-role-policy "${OLD[@]}" --policy-name "$name"
  done
  ask delete-role "${OLD[@]}" || { echo DELETE_FAILED; exit 1; }
fi
old_way
