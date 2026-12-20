#!/usr/bin/env bash
# Body of the aws-region composite action, extracted (Decision 162 R2) so it is shellcheckable and
# directly testable under the literal GitHub composite argv `bash --noprofile --norc -e -o
# pipefail <file>`. That argv, and a `set -euo pipefail` caller, both export SHELLOPTS -- a child
# bash inherits it and re-applies errexit -- so this script may run with -e inherited or (a bare
# `bash resolve.sh`) without it. Every failure path below is an explicit `if`/exit check rather
# than relying on errexit, as materialise_tfvars.sh does.
#
# THE single CI reader of clouds.aws.region in ontheloop/project.yaml (rec-4067, rec-5587): every
# workflow sign-in and every Terraform S3 backend takes the project's one region through this
# action rather than a hardcoded literal, so the platform stays shippable as a tool whose users
# set exactly one region (Decision 202 clause 4). The value is read by scripts/settings/read_setting.py,
# a stdlib reader that runs before any venv.
#
# ROOT is the checkout the action was loaded from ($GITHUB_ACTION_PATH/../../..), never the
# invoking job's working-directory, so a job with working-directory set elsewhere still resolves
# the same file. The settings path below is a Decision 301 cl.4 copy of project-configuration.yaml
# files.project_file (a pre-venv shell step cannot read the registry); tests/test_aws_region_action.py
# holds it equal.

set -uo pipefail

if [ -z "${GITHUB_ACTION_PATH:-}" ]; then
  ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
else
  ROOT="${GITHUB_ACTION_PATH}/../../.."
fi

if ! REGION=$(python3 -I "$ROOT/scripts/settings/read_setting.py" "$ROOT/ontheloop/project.yaml" clouds.aws.region 2>&1); then
  echo "::error::REGION_MISSING ${REGION} -- the project region could not be resolved" >&2
  exit 1
fi

if ! printf '%s' "$REGION" | grep -qE '^[a-z]{2}(-gov)?-[a-z]+-[0-9]$'; then
  echo "::error::REGION_INVALID ontheloop/project.yaml holds '${REGION}', which is not a valid AWS region id" >&2
  exit 1
fi

if [ -n "${GITHUB_ENV:-}" ]; then
  echo "AWS_REGION=${REGION}" >> "$GITHUB_ENV"
  echo "AWS_DEFAULT_REGION=${REGION}" >> "$GITHUB_ENV"
fi

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "aws_region=${REGION}" >> "$GITHUB_OUTPUT"
fi

echo "REGION_OK ${REGION}"
exit 0
