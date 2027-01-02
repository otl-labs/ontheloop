#!/usr/bin/env bash
# Emergency only, run in the new management account as OrganizationAdmin: detach_policy.sh <POLICY_NAME> <OU_NAME>
# Detaches one policy from one OU. Terraform puts it back at the next apply, so a pull request follows.
set -o pipefail
umask 077
[ "$#" = 2 ] || { echo BLOCK_NOT_FILLED; exit 1; }
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
require_management_account role || exit 1
ask() { aws organizations "$@" --output text 2>> "$SITTING_LOG"; }
OU=$(ask list-organizational-units-for-parent --parent-id "$(ask list-roots --query 'Roots[0].Id')" --query "OrganizationalUnits[?Name=='$2'].Id")
POLICY=$(ask list-policies-for-target --target-id "$OU" --filter SERVICE_CONTROL_POLICY --query "Policies[?Name=='$1' && !AwsManaged].Id")
[ -n "$OU" ] && [ "$(wc -w <<< "$POLICY")" = 1 ] || { echo NOT_ATTACHED; exit 1; }
ask detach-policy --policy-id "$POLICY" --target-id "$OU" || { echo DETACH_FAILED; exit 1; }
echo "OU_POLICIES $(ask list-policies-for-target --target-id "$OU" --filter SERVICE_CONTROL_POLICY --query 'Policies[].Name')"
