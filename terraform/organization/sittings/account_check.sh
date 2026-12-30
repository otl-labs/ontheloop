# Sourced by every sitting script (terraform/organization/CLAUDE.md). require_management_account returns 0 only in the
# Organization's own workload-free management account, and makes no write. Never print an account number.
# Usage: require_management_account root|role   (stdin: the expected account number, typed by the operator)
SITTING_LOG="${TMPDIR:-/tmp}/org-sitting.err"
: > "$SITTING_LOG"
unset AWS_PROFILE

require_management_account() {
  local arn have want master probe
  arn=$(aws sts get-caller-identity --query Arn --output text 2>> "$SITTING_LOG")
  have=$(aws sts get-caller-identity --query Account --output text 2>> "$SITTING_LOG")
  case "$1:$arn" in
    root:arn:aws:iam::*:root) echo ROOT_OK ;;
    role:arn:aws:sts::*:assumed-role/OrganizationAdmin/*) echo 'caller-arn check: ADMIN_CHAIN_OK' ;;
    root:*) echo NOT_ROOT; return 1 ;;
    *) echo 'caller-arn check: ADMIN_CHAIN_ABSENT'; return 1 ;;
  esac
  read -rs -p 'Management account number (not shown): ' want
  echo
  want=$(printf '%s' "$want" | tr -d ' -')
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo WRONG_ACCOUNT; return 1; }
  master=$(aws organizations describe-organization --query Organization.MasterAccountId --output text 2>> "$SITTING_LOG") ||
    { echo ORGANIZATION_ABSENT; return 1; }
  [ "$master" = "$have" ] || { echo NOT_MANAGEMENT_ACCOUNT; return 1; }
  # Only NoSuchEntity passes: today's workload account answers with the role, or with a denial.
  if probe=$(aws iam get-role --role-name PlatformAdmin 2>&1 > /dev/null); then
    echo WORKLOAD_ACCOUNT
    return 1
  fi
  case "$probe" in
    *NoSuchEntity*) ;;
    *) echo WORKLOAD_CHECK_UNREADABLE; return 1 ;;
  esac
  ACCOUNT="$have"
  echo ACCOUNT_OK
}
