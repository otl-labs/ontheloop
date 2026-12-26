# rec-4631: emails the operator once for each change the hourly drift check finds that was made outside Terraform and
# that no routine change explains (scripts/ci/unexpected_drift.py puts the metric). It never turns the record red.
# Its actions stay on without the shared local: that local is not code-owned, and only the drift check puts the metric.

resource "aws_cloudwatch_metric_alarm" "unexpected_drift_found" {
  alarm_name          = "agent-platform-unexpected-drift-found"
  alarm_description   = "Something in AWS or Neon was changed outside Terraform. The newest terraform-drift run in GitHub Actions names it (rec-4631)."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "UnexpectedDriftFound"
  namespace           = "AgentPlatform/ConvergenceHealth"
  period              = 300
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Unexpected Drift Found"
  }
}
