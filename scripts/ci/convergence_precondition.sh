#!/usr/bin/env bash
# The convergence precondition of a terraform/personal apply: the sole hard block (Decision 277). Reads the durable record and
# refuses, without overwriting it, when main is not converged (status red), unless this run is the workflow_dispatch that
# names the red commit or an open rec id. An absent record allows the first apply; a read or parse error refuses. Writes
# refused=true|false to GITHUB_OUTPUT, and first checked_at, a second before the read: the drift guard refuses a green write
# over a drift red that is newer. Env: ACK, EVENT_NAME, CONVERGENCE_BUCKET, CONVERGENCE_KEY. Run from the repo root.
set -euo pipefail

echo "checked_at=$(date -u -d '1 second ago' +%Y-%m-%dT%H:%M:%SZ)" >> "$GITHUB_OUTPUT"

# Fail-CLOSED read: the precondition is the SOLE hard block, so a read it cannot complete
# must NOT silently degrade to pass-on-absent. Distinguish a genuinely-absent record
# (NoSuchKey/404 -> first-apply-allowed) from any other error (transient / AccessDenied ->
# REFUSE without overwriting; the operator re-runs once S3 is reachable). s3api get-object
# (not `s3 cp`) so the error class is inspectable.
set +e
READ_ERR=$(aws s3api get-object --bucket "$CONVERGENCE_BUCKET" --key "$CONVERGENCE_KEY" /tmp/convergence-record.json 2>&1 1>/dev/null)
READ_RC=$?
set -e
if [ "$READ_RC" -ne 0 ]; then
  if printf '%s' "$READ_ERR" | grep -qiE 'NoSuchKey|Not Found|404'; then
    echo "No convergence record (pass-on-absent): first apply allowed."
    echo "refused=false" >> "$GITHUB_OUTPUT"
    exit 0
  fi
  echo "refused=true" >> "$GITHUB_OUTPUT"
  echo "::error::CONVERGENCE_READ_ERROR could not read the convergence record; failing CLOSED (NOT pass-on-absent) and NOT overwriting it. Re-run once S3 is reachable. Details: ${READ_ERR}"
  exit 1
fi
REC_JSON=$(cat /tmp/convergence-record.json)
# rec-2209: guard against a non-empty but malformed record (explicit refusal, not an unguarded
# set -e abort). On parse failure emit a distinguishable marker, write refused=true, and exit 1
# WITHOUT overwriting the record -- ci-rca can then dedupe it like a CONVERGENCE_RED refusal.
# Both fields extracted in a single python3 call: a second json.load on the same bytes cannot
# fail independently, so two separate guards was dead code and a misleading second error marker.
if ! PARSE_OUT=$(printf '%s' "$REC_JSON" | python3 -c "import json,sys; r=json.load(sys.stdin); print(r.get('status','')); print(r.get('commit_sha',''))" 2>/dev/null); then
  echo "refused=true" >> "$GITHUB_OUTPUT"
  echo "::error::CONVERGENCE_PARSE_ERROR convergence record exists but could not be parsed as JSON; failing CLOSED and NOT overwriting it. Inspect s3://${CONVERGENCE_BUCKET}/${CONVERGENCE_KEY} and re-file if corrupt."
  exit 1
fi
STATUS=$(printf '%s' "$PARSE_OUT" | sed -n '1p')
RED_COMMIT=$(printf '%s' "$PARSE_OUT" | sed -n '2p')
echo "Convergence record: status=${STATUS} commit=${RED_COMMIT}"
if [ "$STATUS" != "red" ]; then
  echo "Main is converged (status=${STATUS}); proceeding."
  echo "refused=false" >> "$GITHUB_OUTPUT"
  exit 0
fi
# status == red. The ONLY clear path is a workflow_dispatch acknowledge-and-retry whose
# input names the red record's commit SHA or an open rec id (rec-NNNN). The dispatch actor
# + input are the audit trail (Decision 55/72); the agent may dispatch after rec review.
if [ "$EVENT_NAME" = "workflow_dispatch" ] && [ -n "$ACK" ] && { [ "$ACK" = "$RED_COMMIT" ] || printf '%s' "$ACK" | grep -qiE '^rec-[0-9]+$'; }; then
  echo "::notice::CONVERGENCE_ACK acknowledge-and-retry for red commit ${RED_COMMIT} (input=${ACK}); proceeding to clear red on a successful apply."
  echo "refused=false" >> "$GITHUB_OUTPUT"
  exit 0
fi
echo "refused=true" >> "$GITHUB_OUTPUT"
echo "::error::$(REC_JSON="$REC_JSON" python3 -m scripts.ci.convergence_classify --refusal | sed -n '3p')"
exit 1
