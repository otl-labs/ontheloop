#!/usr/bin/env bash
# Accepts the run CI RCA works on: a run of this repository on main whose commit is in the checked-out main's history.
# An automatic start passes the run's fields in RUN_*; a manual start on main passes RUN_ID and the fields are read by id.
# Exit 0 accepts the run; anything else, or a field that cannot be read, exits 1.
set -euo pipefail

refuse() {
  echo "::error::CI RCA did not accept this run: $1"
  exit 1
}

read_run() {
  local attempt fields
  for attempt in 1 2 3; do
    if fields=$(gh api "repos/${GITHUB_REPOSITORY}/actions/runs/${RUN_ID}" \
      --jq '[.event, .head_branch, .head_sha, .repository.full_name, .head_repository.full_name] | map(. // "") + ["end"] | .[]'); then
      { read -r RUN_EVENT && read -r RUN_BRANCH && read -r RUN_SHA && read -r RUN_REPOSITORY && read -r RUN_HEAD_REPOSITORY; } \
        <<< "$fields" || return 1
      return 0
    fi
    [ "$attempt" -eq 3 ] || sleep $((attempt * ${CI_RCA_ACCEPT_WAIT:-10}))
  done
  return 1
}

[ -n "${GITHUB_REPOSITORY:-}" ] || refuse "no repository"

case "${GITHUB_EVENT_NAME:-}" in
  workflow_run) ;;
  workflow_dispatch)
    [ "${GITHUB_REF:-}" = "refs/heads/main" ] || refuse "a manual start runs on main only"
    [[ "${RUN_ID:-}" =~ ^[0-9]+$ ]] || refuse "the run id is not a number"
    read_run || refuse "the run could not be read"
    ;;
  *) refuse "unknown start" ;;
esac

[ "${RUN_REPOSITORY:-}" = "$GITHUB_REPOSITORY" ] || refuse "the run belongs to another repository"
[ "${RUN_HEAD_REPOSITORY:-}" = "$GITHUB_REPOSITORY" ] || refuse "the commit belongs to another repository"
case "${RUN_EVENT:-}" in
  push | schedule | workflow_dispatch | workflow_run) ;;
  *) refuse "the run's event is not one main has" ;;
esac
[ "${RUN_BRANCH:-}" = "main" ] || refuse "the run is not on main"
[[ "${RUN_SHA:-}" =~ ^[0-9a-f]{40}$ ]] || refuse "the run has no commit id"

main_sha=$(git rev-parse --verify 'HEAD^{commit}') || refuse "no main commit is checked out"
git merge-base --is-ancestor "$RUN_SHA" "$main_sha" || refuse "the commit is not in main's history"
echo "Accepted a run of main at ${RUN_SHA}."
