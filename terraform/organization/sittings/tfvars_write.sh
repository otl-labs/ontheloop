#!/usr/bin/env bash
# Run in the new management account as OrganizationAdmin: tfvars_write.sh <VARIABLE>
# Sets one variable in this root's tfvars value, typed twice at a prompt that does not echo; prints names and versions only.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
case "$1" in
  '' | *[!a-z_]* | organization_id | sit_account_id | aws_region) echo BLOCK_NOT_FILLED; exit 1 ;;
esac
grep -q "^variable \"$1\" {" "$HERE/../variables.tf" || { echo VARIABLE_UNKNOWN; exit 1; }
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1
read_tfvars > "$WORK/before" || { cat "$WORK/before"; exit 1; }
BEFORE=$(cut -d' ' -f2 "$WORK/before")
read -rs -p "New value of $1 (not shown): " A; echo
read -rs -p 'Again (not shown): ' B; echo
[ "$A" = "$B" ] && [[ "$A" =~ ^[A-Za-z0-9._+@-]{1,64}$ ]] || { echo VALUE_REJECTED; exit 1; }
grep -vE "^[[:space:]]*$1[[:space:]]*=" "$VARS" | sed '/^$/d' > "$WORK/new"
printf '%s = "%s"\n' "$1" "$A" >> "$WORK/new"
AFTER=$(aws ssm put-parameter --name "$TFVARS_NAME" --type SecureString --key-id alias/aws/ssm --overwrite \
  --value "file://$WORK/new" --query Version --output text 2>> "$SITTING_LOG") || { echo TFVARS_WRITE_FAILED; exit 1; }
echo "TFVARS_VERSION $BEFORE $AFTER"
[ "$AFTER" = "$((BEFORE + 1))" ] || { echo TFVARS_VERSION_SKEW; exit 1; }
echo "KEYS $(cut -d= -f1 "$WORK/new" | tr -d ' ' | sort | tr '\n' ' ')"
