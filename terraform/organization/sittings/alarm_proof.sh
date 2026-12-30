#!/usr/bin/env bash
# Read-only alarm proof, run in the OrganizationAdmin role session after the operator confirmed the e-mail subscription.
set -o pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/account_check.sh"
. "$HERE/terraform_setup.sh"
require_management_account role || exit 1
setup_names || exit 1
TOPIC="arn:aws:sns:$REGION:$ACCOUNT:agent-platform-org-security-alerts"
echo "SUBSCRIPTIONS_CONFIRMED $(aws sns list-subscriptions-by-topic --topic-arn "$TOPIC" \
  --query "length(Subscriptions[?SubscriptionArn!='PendingConfirmation'])" --output text 2>> "$SITTING_LOG")"
aws cloudwatch describe-alarms --alarm-name-prefix agent-platform-org-security- \
  --query 'MetricAlarms[].[AlarmName,Namespace,MetricName]' --output text 2>> "$SITTING_LOG" |
  while read -r alarm space metric; do
    sum=$(aws cloudwatch get-metric-statistics --namespace "$space" --metric-name "$metric" \
      --start-time "$(date -u -d '-6 hours' +%Y-%m-%dT%H:%M:%SZ)" --end-time "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
      --period 21600 --statistics Sum --query 'sum(Datapoints[].Sum)' --output text 2>> "$SITTING_LOG" < /dev/null)
    echo "$alarm $sum"
  done
