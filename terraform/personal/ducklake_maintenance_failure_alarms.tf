# Failures of the maintenance function that no other alarm sees (rec-3908, rec-4117).
# The breaker, breach and liveness alarms live in ducklake_maintenance.tf; the telemetry catalog's in
# ducklake_maintenance_telemetry.tf.

# A scheduled run that crashes, runs out of memory or times out emits no DuckLakeMaintenance metric, so only the
# AWS/Lambda metrics show it. AsyncEventsDropped covers an event Lambda gave up on without a counted error. A failure
# the handler catches returns a 500 body and counts in neither.
resource "aws_cloudwatch_metric_alarm" "ducklake_maintenance_function_failures" {
  alarm_name          = "ducklake-maintenance-function-failures"
  alarm_description   = "A DuckLake maintenance run crashed, timed out or was dropped after its retries (cleanup, merge or control health, either catalog). Read /aws/lambda/agent-platform-ducklake-maintenance at the alarm time to see which. rec-3908."
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  threshold           = 0
  treat_missing_data  = "notBreaching"

  metric_query {
    id = "m1"

    metric {
      metric_name = "Errors"
      namespace   = "AWS/Lambda"
      period      = 3600
      stat        = "Sum"

      dimensions = {
        FunctionName = aws_lambda_function.ducklake_maintenance.function_name
      }
    }
  }

  metric_query {
    id = "m2"

    metric {
      metric_name = "AsyncEventsDropped"
      namespace   = "AWS/Lambda"
      period      = 3600
      stat        = "Sum"

      dimensions = {
        FunctionName = aws_lambda_function.ducklake_maintenance.function_name
      }
    }
  }

  metric_query {
    id          = "e1"
    expression  = "FILL(m1, 0) + FILL(m2, 0)"
    label       = "errors plus dropped events"
    return_data = true
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name    = "DuckLake Maintenance Function Failures Alarm"
    Purpose = "rec-3908 maintenance crash and timeout visibility"
  }
}

# GcDrainCutoffDays is negative only when no cutoff fits the delete budget, so the pass deleted nothing (Decision 193).
# A partial drain is routine and stays quiet. The metric is weekly, so each alarm clears within hours of the pass and
# fires again at the next stuck one; the recovery email does not mean the backlog drained.
resource "aws_cloudwatch_metric_alarm" "ducklake_maintenance_gc_ops_stuck" {
  alarm_name          = "ducklake-maintenance-gc-ops-stuck"
  alarm_description   = "The weekly ops cleanup deleted nothing: its backlog is over the delete budget at every cutoff (Decision 193). Later passes stay stuck until it is drained; an OK only means no new pass has run. rec-3908."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "GcDrainCutoffDays"
  namespace           = "DuckLakeMaintenance"
  period              = 3600
  statistic           = "Minimum"
  threshold           = 0

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  treat_missing_data = "notBreaching"

  tags = {
    Name    = "DuckLake Maintenance GC Ops Stuck Alarm"
    Purpose = "rec-3908 wholly deferred cleanup"
  }
}

resource "aws_cloudwatch_metric_alarm" "ducklake_telemetry_gc_stuck" {
  alarm_name          = "ducklake-telemetry-gc-stuck"
  alarm_description   = "The weekly production telemetry cleanup deleted nothing: its backlog is over the delete budget at every cutoff (Decision 193). Later passes stay stuck until it is drained; an OK only means no new pass has run. rec-3908."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "GcDrainCutoffDays"
  namespace           = "DuckLakeMaintenance"
  period              = 3600
  statistic           = "Minimum"
  threshold           = 0

  dimensions = {
    MetaSchema = local.ducklake_telemetry_prod_meta_schema
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  treat_missing_data = "notBreaching"

  tags = {
    Name    = "DuckLake Telemetry GC Stuck Alarm"
    Purpose = "rec-3908 wholly deferred cleanup"
  }
}

# The ops twin of ducklake_telemetry_merge_failed.
resource "aws_cloudwatch_metric_alarm" "ducklake_maintenance_merge_ops_failed" {
  alarm_name          = "ducklake-maintenance-merge-ops-failed"
  alarm_description   = "An ops merge_ops pass ended with a failed or unclassified table. rec-4117."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "MergeOpsPassFailed"
  namespace           = "DuckLakeMaintenance"
  period              = 3600
  statistic           = "Maximum"
  threshold           = 1

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  treat_missing_data = "notBreaching"

  tags = {
    Name    = "DuckLake Maintenance Merge Ops Failed Alarm"
    Purpose = "rec-4117 failed merge visibility"
  }
}
