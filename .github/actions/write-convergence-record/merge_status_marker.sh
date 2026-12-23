#!/usr/bin/env bash
# The two non-status marker writes of write-convergence-record (Decision 162 extraction; rec-5220, rec-2872).
# Usage: merge_status_marker.sh pending_gated|infra_error. Status is read-modify-written UNCHANGED (anti-masking,
# Decision 55) and verified by read-back; an absent record or status defaults to green (pass-on-absent). Marker
# meanings: docs/contracts/environment-taxonomy.yaml convergence_marker_vocabulary.
#
# pending_gated carries route_reason, who sent the apply for approval, read from REVIEW_OUTCOME (the caller's
# review-outcome input), so it holds wherever the review runs: revise -> reviewer_revise, anything else -> guard.
#
# Env (from action.yml): CONVERGENCE_BUCKET, CONVERGENCE_KEY, SHA, RUN_ID, SERVER_URL, REPO, REVIEW_OUTCOME,
# FAILED_STEP.
set -uo pipefail
set +e

MARKER="${1:-}"
ROUTE_REASON=""
case "$MARKER" in
  pending_gated)
    if [ "${REVIEW_OUTCOME:-}" = "revise" ]; then
      ROUTE_REASON="reviewer_revise"
      SENDER="the plan reviewer (it answered REVISE)"
    else
      ROUTE_REASON="guard"
      SENDER="the deterministic guard (an out-of-budget IAM, trust or destroy change)"
    fi
    echo "Sent to the gated-apply job by ${SENDER}: merging a pending_gated MARKER (non-status field) -- status stays unchanged (anti-masking, Decision 55); routed is not a failure."
    if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
      printf '\n## Waiting for approval\n\nSent by %s.\n' "$SENDER" >> "$GITHUB_STEP_SUMMARY"
    fi
    ;;
  infra_error)
    echo "Pre-apply failure (no apply step ran; failed_step=${FAILED_STEP:-}): merging a non-status infra_error MARKER -- status stays unchanged (anti-masking, Decision 55/154); infrastructure was never touched by an apply this run."
    ;;
  *)
    echo "::error::merge_status_marker: unknown marker '${MARKER}'; nothing was written."
    exit 1
    ;;
esac

TARGET="s3://${CONVERGENCE_BUCKET}/${CONVERGENCE_KEY}"
_status() { python3 -c "import json,sys; print(json.load(sys.stdin).get('status','$1'))" 2>/dev/null || echo "$1"; }

EXISTING=$(aws s3 cp "$TARGET" - 2>/dev/null || echo "{}")
PRIOR_STATUS=$(printf '%s' "$EXISTING" | _status green)
if ! RECORD=$(EXISTING="$EXISTING" MARKER="$MARKER" ROUTE_REASON="$ROUTE_REASON" FAILED_STEP="${FAILED_STEP:-}" \
  ROUTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)" RUN_URL="${SERVER_URL}/${REPO}/actions/runs/${RUN_ID}" python3 -c "
import json, os
env = os.environ
existing = json.loads(env['EXISTING'] or '{}')
existing.setdefault('status', 'green')
marker = {'routed_at': env['ROUTED_AT'], 'run_url': env['RUN_URL'], 'commit_sha': env['SHA']}
if env['MARKER'] == 'pending_gated':
    marker['route_reason'] = env['ROUTE_REASON']
else:
    marker['failed_step'] = env['FAILED_STEP']
existing[env['MARKER']] = marker
print(json.dumps(existing))
"); then
  echo "::error::CONVERGENCE_WRITE_VERIFY could not build the ${MARKER} record; nothing was written."
  exit 1
fi
if ! printf '%s' "$RECORD" | aws s3 cp - "$TARGET" --content-type application/json; then
  echo "::error::CONVERGENCE_WRITE_VERIFY could not write the ${MARKER} marker."
  exit 1
fi
echo "Wrote ${MARKER} marker (status unchanged): ${RECORD}"

READBACK=$(aws s3 cp "$TARGET" - 2>/dev/null || echo "")
READBACK_STATUS=$(printf '%s' "$READBACK" | _status UNREADABLE)
if [ "$READBACK_STATUS" != "$PRIOR_STATUS" ]; then
  echo "::error::CONVERGENCE_WRITE_VERIFY read-back status '${READBACK_STATUS}' != prior status '${PRIOR_STATUS}' after ${MARKER} marker merge; status must stay unchanged on this episode."
  exit 1
fi
# Only the keys written here: a concurrent drift tick may add drift_flagged_at to the same marker.
if ! RECORD="$RECORD" READBACK="$READBACK" MARKER="$MARKER" python3 -c "
import json, os, sys
written, found = (json.loads(os.environ[k]).get(os.environ['MARKER']) or {} for k in ('RECORD', 'READBACK'))
sys.exit(any(found.get(key) != value for key, value in written.items()))
"; then
  echo "::error::CONVERGENCE_WRITE_VERIFY the ${MARKER} marker read back is not the one written."
  exit 1
fi
echo "Convergence record read-back verified: status unchanged (${READBACK_STATUS}), ${MARKER} marker present."
