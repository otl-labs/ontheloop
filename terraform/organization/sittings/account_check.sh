# Sourced by every sitting script (terraform/organization/CLAUDE.md). Each require_* function returns 0 only in the one
# account it names, and makes no write. Never print an account number.
# Usage: require_management_account root|role | require_first_organization_account | require_sit_account <role name>
#   (stdin: the number of the account the operator means to be in, typed by the operator)
SITTING_LOG="${TMPDIR:-/tmp}/org-sitting.err"
: > "$SITTING_LOG"
unset AWS_PROFILE

# read_number <prompt>: the typed number without spaces or dashes, in TYPED.
read_number() {
  read -rs -p "$1 (not shown): " TYPED
  echo
  TYPED=$(printf '%s' "$TYPED" | tr -d ' -')
}

# read_caller <account label>: ACCOUNT is the caller's account when the typed number equals it, MASTER its Organization's.
read_caller() {
  local have
  have=$(aws sts get-caller-identity --query Account --output text 2>> "$SITTING_LOG")
  read_number "$1 account number"
  [ -n "$TYPED" ] && [ "$TYPED" = "$have" ] || { echo WRONG_ACCOUNT; return 1; }
  MASTER=$(aws organizations describe-organization --query Organization.MasterAccountId --output text 2>> "$SITTING_LOG") ||
    { echo ORGANIZATION_ABSENT; return 1; }
  ACCOUNT="$have"
}

# role_session <role name>: the caller is that role's session.
role_session() {
  case "$(aws sts get-caller-identity --query Arn --output text 2>> "$SITTING_LOG")" in
    arn:aws:sts::*:assumed-role/"$1"/*) echo 'caller-arn check: ADMIN_CHAIN_OK' ;;
    *) echo 'caller-arn check: ADMIN_CHAIN_ABSENT'; return 1 ;;
  esac
}

# workload_probe: absent, present or unreadable, for role PlatformAdmin, which only today's workload account holds.
workload_probe() {
  local answer
  if answer=$(aws iam get-role --role-name PlatformAdmin 2>&1 > /dev/null); then echo present; return; fi
  case "$answer" in
    *NoSuchEntity*) echo absent ;;
    *AccessDenied*) echo denied ;;
    *) echo unreadable ;;
  esac
}

require_management_account() {
  if [ "$1" = root ]; then
    case "$(aws sts get-caller-identity --query Arn --output text 2>> "$SITTING_LOG")" in
      arn:aws:iam::*:root) echo ROOT_OK ;;
      *) echo NOT_ROOT; return 1 ;;
    esac
  else
    role_session OrganizationAdmin || return 1
  fi
  read_caller 'New management' || return 1
  [ "$MASTER" = "$ACCOUNT" ] || { echo NOT_MANAGEMENT_ACCOUNT; return 1; }
  # Only NoSuchEntity passes: today's workload account answers with the role, or with a denial.
  case "$(workload_probe)" in
    absent) ;;
    present) echo WORKLOAD_ACCOUNT; return 1 ;;
    *) echo WORKLOAD_CHECK_UNREADABLE; return 1 ;;
  esac
  echo ACCOUNT_OK
}

# Today's workload account, which manages the first Organization. Its OrganizationAdmin may be refused the probe.
require_first_organization_account() {
  role_session OrganizationAdmin || return 1
  read_caller Production || return 1
  [ "$MASTER" = "$ACCOUNT" ] || { echo NOT_MANAGEMENT_ACCOUNT; return 1; }
  case "$(workload_probe)" in
    present | denied) ;;
    absent) echo NEW_MANAGEMENT_ACCOUNT; return 1 ;;
    *) echo WORKLOAD_CHECK_UNREADABLE; return 1 ;;
  esac
  echo ACCOUNT_OK
}

require_sit_account() {
  role_session "$1" || return 1
  read_caller SIT || return 1
  [ "$MASTER" != "$ACCOUNT" ] || { echo NOT_A_MEMBER_ACCOUNT; return 1; }
  echo ACCOUNT_OK
}

# trusted_account: the account number AccountAdmin's trust names, which is the new management account's. Never print it.
trusted_account() {
  aws iam get-role --role-name AccountAdmin --query 'Role.AssumeRolePolicyDocument.Statement[0].Principal.AWS' \
    --output text 2>> "$SITTING_LOG" | cut -d: -f5
}

# old_way: whether the first Organization's role still opens this account.
old_way() {
  local answer
  if answer=$(aws iam get-role --role-name OrganizationAccountAccessRole 2>&1 > /dev/null); then
    echo 'OLD_WAY present'
  else
    case "$answer" in
      *NoSuchEntity*) echo 'OLD_WAY absent' ;;
      *) echo 'OLD_WAY unreadable' ;;
    esac
  fi
}
