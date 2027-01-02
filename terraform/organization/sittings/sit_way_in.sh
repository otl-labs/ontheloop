#!/usr/bin/env bash
# Run once in the SIT account before the move, as OrganizationAccountAccessRole: creates role AccountAdmin, which only
# org-admin-operator of the new management account may enter, with MFA. The caller's own role is not changed.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_sit_account OrganizationAccountAccessRole || exit 1
read_number 'New management account number'
NEW="$TYPED"
read_number 'New management account number again'
[ "$NEW" = "$TYPED" ] && [[ "$NEW" =~ ^[0-9]{12}$ ]] && [ "$NEW" != "$ACCOUNT" ] && [ "$NEW" != "$MASTER" ] ||
  { echo NEW_NUMBER_REJECTED; exit 1; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
sed "s/\${account_id}/$NEW/g" "$HERE/../policies/member_operator_trust.json.tftpl" > "$WORK/trust.json"
cat > "$WORK/deny.json" << 'JSON'
{"Version": "2012-10-17", "Statement": [{"Sid": "DenyTrailTamper", "Effect": "Deny", "Action": ["cloudtrail:StopLogging", "cloudtrail:DeleteTrail"], "Resource": "*"}]}
JSON
{
  if aws iam get-role --role-name AccountAdmin; then
    aws iam update-assume-role-policy --role-name AccountAdmin --policy-document "file://$WORK/trust.json"
  else
    aws iam create-role --role-name AccountAdmin --max-session-duration 3600 --assume-role-policy-document "file://$WORK/trust.json"
  fi &&
    aws iam put-role-policy --role-name AccountAdmin --policy-name DenyTrailTamper --policy-document "file://$WORK/deny.json" &&
    aws iam attach-role-policy --role-name AccountAdmin --policy-arn arn:aws:iam::aws:policy/AdministratorAccess
} > /dev/null 2>> "$SITTING_LOG" && echo WAY_IN_MADE || { echo WAY_IN_FAILED; exit 1; }
old_way
