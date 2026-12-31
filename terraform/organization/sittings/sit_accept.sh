#!/usr/bin/env bash
# Run in the SIT account as AccountAdmin: accepts the one invitation sent by the account that role trusts, and no other.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_sit_account AccountAdmin || exit 1
ask() { aws organizations "$@" --output text 2>> "$SITTING_LOG"; }
# The error's name from the last failed call, never its message.
error_name() { tail -n 1 "$SITTING_LOG" | grep -oE '\([A-Za-z]+\)|[A-Z]+(_[A-Z]+)+'; }
NEW=$(trusted_account)
[ -n "$NEW" ] || { echo TRUST_UNREADABLE; exit 1; }
[ "$MASTER" != "$NEW" ] || { echo ALREADY_MOVED; exit 0; }
# An invitation's ARN carries the number of the management account that sent it.
ROWS=$(ask list-handshakes-for-account --filter ActionType=INVITE \
  --query "Handshakes[?State=='OPEN'].[Id,Arn,join(',',Resources[?Type=='VERIFICATION_METHOD'].Value)]" | awk -v new="$NEW" '{split($2, a, ":"); if (a[5] == new) print $1, $3}')
[ "$(grep -c . <<< "$ROWS")" = 1 ] || { echo "INVITES_FROM_NEW $(grep -c . <<< "$ROWS")"; exit 1; }
read -r ID METHOD <<< "$ROWS"
CODE=()
if [ "$METHOD" = ONE_TIME_PASSCODE ]; then
  aws organizations accept-handshake --handshake-id "$ID" --one-time-passcode 0 --generate-cli-skeleton output > /dev/null 2>> "$SITTING_LOG" ||
    { echo CLI_TOO_OLD; exit 1; }
  # ResendOneTimePasscode names its handshake --resource-id, not --handshake-id.
  SENT=0
  while read -r -s -p "Code e-mailed to SIT's address (press Enter alone for a new code): " TYPED && echo && [ -z "$TYPED" ]; do
    [ "$SENT" -lt 3 ] || { echo NO_CODES_LEFT; exit 1; }
    SENT=$((SENT + 1))
    LEFT=$(ask resend-one-time-passcode --resource-id "$ID") || { echo RESEND_FAILED; error_name; exit 1; }
    echo "CODES_LEFT $LEFT"
  done
  [[ "$TYPED" =~ ^[A-Za-z0-9]{1,20}$ ]] || { echo CODE_REJECTED; exit 1; }
  CODE=(--one-time-passcode "$TYPED")
fi
ask accept-handshake --handshake-id "$ID" "${CODE[@]}" > /dev/null || { echo ACCEPT_FAILED; error_name; exit 1; }
echo ACCEPTED
for _ in 1 2 3 4 5 6; do
  [ "$(ask describe-organization --query Organization.MasterAccountId)" = "$NEW" ] && { echo 'MANAGED_BY new'; exit 0; }
  sleep "${SETTLE_SECONDS:-10}"
done
echo 'MANAGED_BY unconfirmed'
exit 1
