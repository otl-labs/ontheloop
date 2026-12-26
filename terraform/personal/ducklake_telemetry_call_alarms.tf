# Telemetry calls that fail or are refused on the route agents use (rec-6630, audit finding TRW-03).
# The reader's and the writer's own failures are in their errors alarms (ducklake_telemetry_reader.tf,
# ducklake_telemetry_writer.tf). These alarms report availability, so they sit outside the platform-security family on
# purpose; the content reader's change and access alarms stay in it (terraform/bootstrap, Decision 270 cl.3). Its tamper
# alarm pages when any alarm is deleted or switched off; only a changed bar or action here would go through CI unannounced.
locals {
  # The function is declared in terraform/bootstrap/telemetry_content_reader.tf; a test holds the two names equal.
  ducklake_telemetry_content_function = "agent-platform-ducklake-telemetry-content"
}

resource "aws_cloudwatch_metric_alarm" "ducklake_telemetry_content_failures" {
  alarm_name          = "ducklake-telemetry-content-failures"
  alarm_description   = "The transcript content reader answered a call with its own 5xx. Read platform-security-telemetry-content-access at the alarm time for the error; it clears after an hour without one. rec-6630."
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 4
  datapoints_to_alarm = 1
  metric_name         = "HandledFailures"
  namespace           = "DuckLakeInvocation"
  period              = 900
  statistic           = "Sum"
  threshold           = 0
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = local.ducklake_telemetry_content_function
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name    = "DuckLake Telemetry Content Failures Alarm"
    Purpose = "rec-6630 content reader 5xx answers"
  }
}

# The read client gives up after 6 refusals of one call (ducklake_reader_retry.BUSY_MAX_ATTEMPTS).
resource "aws_cloudwatch_metric_alarm" "ducklake_telemetry_reader_refused" {
  alarm_name          = "ducklake-telemetry-reader-refused"
  alarm_description   = "Calls to the telemetry reader function were refused because every reserved slot was busy, often enough that a caller may have given up. It clears after 20 quiet minutes. rec-6630."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 4
  datapoints_to_alarm = 1
  metric_name         = "Throttles"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  threshold           = 6
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = aws_lambda_function.ducklake_telemetry_reader.function_name
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name    = "DuckLake Telemetry Reader Refused Calls Alarm"
    Purpose = "rec-6630 refused telemetry calls"
  }
}

# The writer's client gives up at the first refusal on the agents' route.
resource "aws_cloudwatch_metric_alarm" "ducklake_telemetry_writer_refused" {
  alarm_name          = "ducklake-telemetry-writer-refused"
  alarm_description   = "Calls to the telemetry writer function were refused because every reserved slot was busy, often enough that a caller may have given up. It clears after 20 quiet minutes. rec-6630."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 4
  datapoints_to_alarm = 1
  metric_name         = "Throttles"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = aws_lambda_function.ducklake_telemetry_writer.function_name
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name    = "DuckLake Telemetry Writer Refused Calls Alarm"
    Purpose = "rec-6630 refused telemetry calls"
  }
}

# The content reader serves one call at a time by design, so only a pile-up counts: five calls' worth of retries.
resource "aws_cloudwatch_metric_alarm" "ducklake_telemetry_content_refused" {
  alarm_name          = "ducklake-telemetry-content-refused"
  alarm_description   = "Calls to the telemetry content function were refused because every reserved slot was busy, often enough that a caller may have given up. It clears after 20 quiet minutes. rec-6630."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 4
  datapoints_to_alarm = 1
  metric_name         = "Throttles"
  namespace           = "AWS/Lambda"
  period              = 300
  statistic           = "Sum"
  threshold           = 30
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = local.ducklake_telemetry_content_function
  }

  alarm_actions = [aws_sns_topic.alerts.arn]
  ok_actions    = [aws_sns_topic.alerts.arn]

  tags = {
    Name    = "DuckLake Telemetry Content Refused Calls Alarm"
    Purpose = "rec-6630 refused telemetry calls"
  }
}
