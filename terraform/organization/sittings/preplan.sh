#!/usr/bin/env bash
# Pre-merge gate, run in the OrganizationAdmin role session: creates this account's state bucket if absent (its one
# write), then a read-only plan and a live check of every metric filter pattern against the event fixture.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1

aws iam get-account-summary --query 'SummaryMap.[AccountMFAEnabled,AccountAccessKeysPresent]' --output text \
  2>> "$SITTING_LOG" | awk '{print "ROOT_MFA " $1; print "ROOT_KEYS " $2}'
echo "ORG_ACCOUNTS $(aws organizations list-accounts --query 'length(Accounts)' --output text 2>> "$SITTING_LOG")"
echo "ORG_CREATED $(aws organizations list-accounts --query 'Accounts[0].JoinedTimestamp' --output text 2>> "$SITTING_LOG")"
if aws s3api head-bucket --bucket "$BUCKET" --expected-bucket-owner "$ACCOUNT" > /dev/null 2> "$WORK/head.err"; then
  echo BUCKET_OWNED
elif grep -q '(404)' "$WORK/head.err"; then
  aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration "LocationConstraint=$REGION" \
    > /dev/null 2>> "$SITTING_LOG" || { echo BUCKET_CREATE_FAILED; exit 1; }
  echo BUCKET_CREATED
else
  cat "$WORK/head.err" >> "$SITTING_LOG"
  echo BUCKET_UNREADABLE
  exit 1
fi
read_sit_id && install_terraform && init_root && plan_root "$WORK/head.bin" -lock=false || exit 1
python3 -I "$REPO/scripts/organization_sittings/filter_check.py" "$REPO/tests/fixtures/organization_security_filter_events.json" "$WORK/head.bin.json" \
  2>> "$SITTING_LOG" || echo FILTER_CHECK_FAILED
echo "HEAD $(git -C "$REPO" rev-parse HEAD)"
