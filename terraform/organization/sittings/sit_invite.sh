#!/usr/bin/env bash
# Run in the new management account as OrganizationAdmin: sit_invite.sh send|show|cancel
# One invitation to SIT, by the e-mail address in this root's tfvars value, so no account number is typed or stored.
set -o pipefail
umask 077
case "$1" in send | show | cancel) ;; *) echo BLOCK_NOT_FILLED; exit 1 ;; esac
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1
ask() { aws organizations "$@" --output text 2>> "$SITTING_LOG"; }
open_invites() { ask list-handshakes-for-organization --filter ActionType=INVITE --query "Handshakes[?State=='OPEN' || State=='REQUESTED'].$1"; }
IDS=$(open_invites Id) || { echo INVITES_UNREADABLE; exit 1; }
COUNT=$(wc -w <<< "$IDS")
if [ "$1" = cancel ]; then
  [ "$COUNT" = 1 ] || { echo "INVITES_OPEN $COUNT"; exit 1; }
  ask cancel-handshake --handshake-id "$IDS" > /dev/null && echo INVITE_CANCELLED || { echo CANCEL_FAILED; exit 1; }
elif [ "$1" = send ]; then
  [ "$COUNT" = 0 ] || { echo INVITE_ALREADY_OPEN; exit 1; }
  MADE=$(date -d "$(ask list-accounts --query "Accounts[?Id=='$ACCOUNT'].JoinedTimestamp")" +%s 2>> "$SITTING_LOG") ||
    { echo ORGANIZATION_AGE_UNREADABLE; exit 1; }
  [ "$(date +%s)" -ge "$((MADE + 7 * 86400))" ] || { echo "TOO_EARLY until $(date -u -d "@$((MADE + 7 * 86400))" +%Y-%m-%dT%H:%MZ)"; exit 1; }
  read_tfvars || exit 1
  EMAIL=$(sed -n 's/^[[:space:]]*sit_account_email[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$VARS")
  [ -n "$EMAIL" ] || { echo SIT_EMAIL_ABSENT; exit 1; }
  ask invite-account-to-organization --target "Id=$EMAIL,Type=EMAIL" > /dev/null && echo INVITE_SENT || { echo INVITE_FAILED; exit 1; }
fi
echo "INVITES_OPEN $(open_invites Id | wc -w)"
echo "INVITE_EXPIRES $(open_invites ExpirationTimestamp)"
