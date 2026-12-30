#!/usr/bin/env bash
# CI RCA step bodies moved out of .github/workflows/ci-rca.yml (rec-5500, Decision 162 cl.3).
# Subcommands: prompt [BUNDLES_DIR], reference [OUT_DIR], check [OUTPUT], mark [OUTPUT] [FALLBACK_FILED].
# -e only: the runner runs these steps with its default `bash -e`, so pipefail and nounset stay off as they were inline.
set -e

prompt() {
  local BUNDLES="${1:-/tmp/ci-rca-bundles}"
  EVIDENCE_CONTEXT=""
  if ls "$BUNDLES"/*.json 2>/dev/null >/dev/null 2>&1; then
    EVIDENCE_CONTEXT=" Evidence bundle(s) are at ${BUNDLES}/ -- bundle files (one JSON per failed check): $(ls "$BUNDLES"/*.json | tr '\n' ' '). Primary bundle SHA: ${BUNDLE_SHA}. Primary S3 URI: ${BUNDLE_S3_URI}. Pending path: ${BUNDLE_PATH}. Local bundle path: ${BUNDLE_LOCAL}."
  fi
  if [ "$BUNDLE_ABSENT" = "true" ]; then
    EVIDENCE_CONTEXT=" No evidence bundle was generated for this run (bundle_absent=true) -- you have zero deterministic evidence. You MUST set detection_gap.earliest_viable_gate='undetermined', rca_confidence='undetermined', and file the rec anyway so it routes to mandatory human review (preflight 'CI-RCA Mandatory Human Review'). Do NOT guess earliest_viable_gate/escape_mode without a bundle."
  fi
  PROMPT="Apply the .claude/agents/scheduled/ci-rca.md instructions to failed CI run ${RUN_ID}. The failed log is at /tmp/ci-rca-failed.log.${EVIDENCE_CONTEXT}${RANGE_NOTE}"
  printf '%s' "$PROMPT"
}

_capped() {
  local limit="$1" out="$2"
  head -c "$((limit + 1))" > "$out"
  if [ "$(wc -c < "$out")" -gt "$limit" ]; then
    truncate -s "$limit" "$out"
    printf '\n[cut at %s bytes]\n' "$limit" >> "$out"
  fi
}

reference() {
  local out="${1:-/tmp}" head prev
  head=$(git rev-parse --verify --quiet --end-of-options "${CI_RCA_RANGE_HEAD:-HEAD}^{commit}") || head=$(git rev-parse --verify HEAD)
  prev="${CI_RCA_RANGE_PREV:-HEAD^}"
  [ "$prev" != "HEAD^" ] || prev="${head}^"
  prev=$(git rev-parse --verify --quiet --end-of-options "${prev}^{commit}") || prev=$(git rev-parse --verify "${head}^")
  bin/venv-python -m scripts.ops_data_portal --guidance --source ci_rca > "$out/ci-rca-guidance.yaml"
  test -s "$out/ci-rca-guidance.yaml"
  git log -n 100 --date=iso-strict --format='%ncommit %H%n%ad %s' --name-only "$head" | _capped 200000 "$out/ci-rca-git-log.txt"
  { git diff --stat=200 "$prev" "$head" && echo && git diff "$prev" "$head"; } | _capped 400000 "$out/ci-rca-range.patch"
}

check() {
  local output="${1:-/tmp/ci-rca-output.json}" filed_pairs rec_id id shown=""
  bin/venv-python -m scripts.ci_rca.filing --summary "$output" || true
  filed_pairs=$(bin/venv-python -m scripts.ci_rca.filing --all "$output" || true)
  if [ -z "$filed_pairs" ]; then
    echo "::error::ci-rca agent filed no recommendation (no FILED: marker in output)"
    exit 1
  fi
  rec_id=$(bin/venv-python -m scripts.ci_rca.filing "$output" || true)
  if [ -z "$rec_id" ]; then
    rec_id=$(echo "$filed_pairs" | tail -1 | cut -d, -f1)
  fi
  echo "rec_id=${rec_id}" >> "$GITHUB_OUTPUT"
  while IFS=, read -r id _; do
    if ! [[ "$id" =~ ^rec-[0-9]{1,7}$ ]] && [ "$id" != "$CI_RCA_SMOKE_ID" ]; then
      id=unrecognised
    fi
    shown="$shown $id"
  done <<< "$filed_pairs"
  echo "ci-rca filed:$shown"
}

mark() {
  local output="${1:-/tmp/ci-rca-output.json}" fallback_filed="${2:-/tmp/ci-rca-fallback-filed.txt}"
  if [ -n "$ANCHOR_SHA" ]; then
    { bin/venv-python -m scripts.ci_rca.fallback pairs "$output" "$fallback_filed" || bin/venv-python -m scripts.ci_rca.filing --all "$output"; } | while IFS=',' read -r REC_ID CAT; do
      [ -z "$REC_ID" ] && continue
      [ -z "$CAT" ] && CAT="unknown"
      CONTEXT="ci-rca/${WORKFLOW_SLUG}/${CAT}"
      gh api "repos/${GITHUB_REPOSITORY}/statuses/${ANCHOR_SHA}" \
        --method POST \
        --field state=success \
        --field context="${CONTEXT}" \
        --field description="ci-rca filed ${REC_ID} for this failure"
    done
  fi
}

case "${1:-}" in
  prompt | reference | check | mark)
    cmd="$1"
    shift
    "$cmd" "$@"
    ;;
  *)
    echo "usage: ci_rca_steps.sh prompt [BUNDLES_DIR] | reference [OUT_DIR] | check [OUTPUT] | mark [OUTPUT] [FALLBACK_FILED]" >&2
    exit 2
    ;;
esac
