#!/usr/bin/env bash
# One-time seed, run as root with MFA in the new management account: the operator user, its group and OrganizationAdmin,
# rendered from this root's own policy templates. management_admin.tf adopts all of them by import.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account root || exit 1
setup_names || exit 1

for name in organization_admin organization_admin_trust assume_organization_admin; do
  sed -e "s/\${account_id}/$ACCOUNT/g" -e "s/\${region}/$REGION/g" "$ROOT/policies/$name.json.tftpl" > "$WORK/$name.json"
done
U=org-admin-operator
G=agent-platform-org-admin-operators
{
  aws iam create-user --user-name "$U" &&
    aws iam wait user-exists --user-name "$U" &&
    sleep "${SEED_SETTLE_SECONDS:-10}" &&
    aws iam create-group --group-name "$G" &&
    aws iam put-group-policy --group-name "$G" --policy-name AssumeOrganizationAdmin \
      --policy-document "file://$WORK/assume_organization_admin.json" &&
    aws iam add-user-to-group --user-name "$U" --group-name "$G" &&
    aws iam create-role --role-name OrganizationAdmin --max-session-duration 3600 \
      --assume-role-policy-document "file://$WORK/organization_admin_trust.json" &&
    aws iam put-role-policy --role-name OrganizationAdmin --policy-name OrganizationAdminOps \
      --policy-document "file://$WORK/organization_admin.json"
} > /dev/null 2>> "$SITTING_LOG" && echo SEED_OK || { echo SEED_FAILED; exit 1; }
