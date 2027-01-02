# Sourced after require_management_account. Installs the pinned terraform, reads the tfvars and inits the root on this
# account's own state bucket. Sets ROOT, REGION, BUCKET, VARS, WORK, ORG_ID and SIT_ID (empty until SIT is a member).
TFVARS_NAME=/secret/agent-platform-terraform-organization-tfvars

setup_names() {
  REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
  ROOT="$REPO/terraform/organization"
  REGION=$(python3 -I "$REPO/scripts/settings/read_setting.py" "$REPO/ontheloop/project.yaml" clouds.aws.region 2>> "$SITTING_LOG")
  [ -n "$REGION" ] || { echo REGION_ABSENT; return 1; }
  export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" CHECKPOINT_DISABLE=1
  BUCKET="agent-platform-organization-tfstate-$ACCOUNT-$REGION"
  WORK=$(mktemp -d)
  trap 'rm -rf "$WORK"' EXIT
}

install_terraform() {
  local version platform zip
  version=$(tr -d '[:space:]' < "$REPO/config/terraform-version")
  case "$(uname -m)" in
    x86_64) platform=linux_amd64 ;;
    aarch64) platform=linux_arm64 ;;
    *) echo UNSUPPORTED_ARCH; return 1 ;;
  esac
  zip="terraform_${version}_${platform}.zip"
  mkdir -p "$WORK/bin" "$WORK/plugins"
  {
    curl -fsSL -o "$WORK/$zip" "https://releases.hashicorp.com/terraform/$version/$zip" &&
      curl -fsSL -o "$WORK/sums" "https://releases.hashicorp.com/terraform/$version/terraform_${version}_SHA256SUMS" &&
      (cd "$WORK" && grep " $zip\$" sums | sha256sum -c --quiet -) &&
      unzip -qo "$WORK/$zip" -d "$WORK/bin"
  } >> "$SITTING_LOG" 2>&1 || { echo TERRAFORM_INSTALL_FAILED; return 1; }
  export PATH="$WORK/bin:$PATH" TF_DATA_DIR="$WORK/tfdata" TF_PLUGIN_CACHE_DIR="$WORK/plugins"
  echo "TF_VERSION $version"
}

read_tfvars() {
  VARS="$WORK/vars.tfvars"
  aws ssm get-parameter --name "$TFVARS_NAME" --with-decryption --output json 2>> "$SITTING_LOG" |
    python3 -I -c "import json,sys; p=json.load(sys.stdin)['Parameter']; open(sys.argv[1], 'w').write(p['Value'] + '\n'); print('TFVARS_VERSION', p['Version'])" "$VARS" 2>> "$SITTING_LOG"
  [ -s "$VARS" ] || { echo TFVARS_ABSENT; return 1; }
}

# read_sit_id: an unreadable list, or two members named SIT, stops the script, so no plan runs on a guess.
read_sit_id() {
  SIT_ID=$(aws organizations list-accounts --query "Accounts[?Name=='SIT'].Id" --output text 2>> "$SITTING_LOG") ||
    { echo ACCOUNTS_UNREADABLE; return 1; }
  [[ "$SIT_ID" =~ ^([0-9]{12})?$ ]] || { echo SIT_NOT_UNIQUE; return 1; }
  echo "SIT_MEMBERS $([ -n "$SIT_ID" ] && echo 1 || echo 0)"
}

init_root() {
  read_tfvars || return 1
  ORG_ID=$(aws organizations describe-organization --query Organization.Id --output text 2>> "$SITTING_LOG")
  [ -n "$ORG_ID" ] || { echo ORGANIZATION_ABSENT; return 1; }
  terraform -chdir="$ROOT" init -input=false -lockfile=readonly -backend-config="bucket=$BUCKET" \
    -backend-config="region=$REGION" > /dev/null 2>> "$SITTING_LOG" || { echo INIT_FAILED; return 1; }
  echo "ROOT_TREE $(git -C "$REPO" rev-parse HEAD:terraform/organization)"
}

# plan_root <out file> [terraform plan flags]: saves the plan and prints its counts and digest, never its values.
plan_root() {
  local out="$1"
  shift
  terraform -chdir="$ROOT" plan -input=false -no-color -detailed-exitcode "$@" -var-file="$VARS" \
    -var "organization_id=$ORG_ID" -var "sit_account_id=$SIT_ID" -out="$out" > /dev/null 2>> "$SITTING_LOG"
  PLAN_EXIT=$?
  terraform -chdir="$ROOT" show -json "$out" > "$out.json" 2>> "$SITTING_LOG"
  python3 -I "$REPO/scripts/organization_sittings/plan_summary.py" "$out.json" 2>> "$SITTING_LOG" || { echo PLAN_UNREADABLE; return 1; }
  echo "PLAN_EXIT $PLAN_EXIT"
}
