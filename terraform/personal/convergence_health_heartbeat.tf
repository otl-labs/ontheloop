# rec-6000 (silent-loss audit SL-03): second-substrate dead-man for the convergence-health liveness sweep. The sweep
# (the watcher of every scheduled loop) puts LivenessSweepSucceeded after each green run on main; CloudWatch judges
# its absence on AWS's clock, so a GitHub outage, a red or skipped sweep or a dead dispatcher all read as missing data
# (breaching). Precedent: Decision 267's not-fired alarms in scheduled_workflow_dispatch.tf.

resource "aws_cloudwatch_metric_alarm" "convergence_health_liveness_sweep_dead_man" {
  alarm_name          = "agent-platform-convergence-health-liveness-sweep-dead-man"
  alarm_description   = "No successful convergence-health liveness sweep was recorded for two hourly periods (rec-6000)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "LivenessSweepSucceeded"
  namespace           = "AgentPlatform/ConvergenceHealth"
  period              = 3600
  statistic           = "SampleCount"
  threshold           = 1
  treat_missing_data  = "breaching"

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]
  ok_actions      = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Convergence Health Liveness Sweep Dead Man"
  }
}
