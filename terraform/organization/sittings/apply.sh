#!/usr/bin/env bash
# Post-merge apply, run in the OrganizationAdmin role session:
#   apply.sh <PLAN_DIGEST> <ROOT_TREE> <TFVARS_VERSION>   (the three lines preplan.sh printed at the reviewed head)
set -o pipefail
umask 077
[ "$#" = 3 ] || { echo BLOCK_NOT_FILLED; exit 1; }
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1
read_sit_id || exit 1
install_terraform && init_root > "$WORK/init.txt" || { cat "$WORK/init.txt"; exit 1; }
grep -qx "ROOT_TREE $2" "$WORK/init.txt" || { echo TREE_MISMATCH; exit 1; }
grep -qx "TFVARS_VERSION $3" "$WORK/init.txt" || { echo TFVARS_VERSION_CHANGED; exit 1; }
plan_root "$WORK/merge.bin" > "$WORK/plan.txt" || { cat "$WORK/plan.txt"; exit 1; }
cat "$WORK/plan.txt"
grep -qx "PLAN_DIGEST $1" "$WORK/plan.txt" && [ "$PLAN_EXIT" = 2 ] || { echo APPLY_SKIPPED; exit 1; }
terraform -chdir="$ROOT" apply -input=false -no-color "$WORK/merge.bin" 2>> "$SITTING_LOG" | grep -E '^Apply complete!'
[ "${PIPESTATUS[0]}" = 0 ] && echo APPLY_OK || echo APPLY_FAILED
plan_root "$WORK/after.bin" -lock=false | sed 's/^/AFTER /'
{
  TOP=$(aws organizations list-roots --query 'Roots[0].Id' --output text)
  echo "SCP_TYPE $(aws organizations list-roots --query "Roots[0].PolicyTypes[?Type=='SERVICE_CONTROL_POLICY'].Status" --output text)"
  echo "ROOT_FEATURES $(aws iam list-organizations-features --query EnabledFeatures --output text)"
  echo "OUS $(aws organizations list-organizational-units-for-parent --parent-id "$TOP" --query 'OrganizationalUnits[].Name' --output text)"
  SIT=$(aws organizations list-organizational-units-for-parent --parent-id "$TOP" --query "OrganizationalUnits[?Name=='sit'].Id" --output text)
  echo "SIT_OU_POLICIES $(aws organizations list-policies-for-target --target-id "$SIT" --filter SERVICE_CONTROL_POLICY --query 'Policies[].Name' --output text)"
  PARENT=$([ -z "$SIT_ID" ] || aws organizations list-parents --child-id "$SIT_ID" --query 'Parents[0].Id' --output text)
  echo "SIT_PARENT $([ -z "$SIT_ID" ] && echo none || { [ "$PARENT" = "$SIT" ] && echo sit || echo other; })"
  echo "ORG_ACCOUNTS $(aws organizations list-accounts --query 'length(Accounts)' --output text)"
  echo "TRAIL_LOGGING $(aws cloudtrail get-trail-status --name agent-platform-org-security-trail --query IsLogging --output text)"
  echo "TRAIL_FOR_ORGANIZATION $(aws cloudtrail get-trail --name agent-platform-org-security-trail --query Trail.IsOrganizationTrail --output text)"
  # CloudTrail's own role puts the trail in each member; without it only this account is logged.
  ROLE=$(aws iam get-role --role-name AWSServiceRoleForCloudTrail --query Role.RoleName --output text 2>&1)
  echo "TRAIL_ROLE $(case "$ROLE" in AWSServiceRoleForCloudTrail) echo present ;; *NoSuchEntity*) echo absent ;; *) echo unreadable ;; esac)"
  echo "ALARMS $(aws cloudwatch describe-alarms --alarm-name-prefix agent-platform-org-security- --query 'length(MetricAlarms)' --output text)"
} 2>> "$SITTING_LOG"
echo "MERGE_SHA $(git -C "$REPO" rev-parse HEAD)"
