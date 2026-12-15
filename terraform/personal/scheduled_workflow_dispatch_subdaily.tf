# Sub-daily register rows (rec-5972, Decision 297 cl.5): one rule, target, invoke permission and not-fired alarm each, written out
# literally (Decision 238 cl.4 screen). The stack test holds every block equal to config/lambda/scheduled_workflow_dispatcher/schedules.yaml.

resource "aws_cloudwatch_event_rule" "workflow_dispatch_ci_rca_watchdog" {
  name                = "agent-platform-workflow-dispatch-ci-rca-watchdog"
  description         = "Start ci-rca-watchdog.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(23 * * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch ci-rca-watchdog"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_ci_rca_watchdog" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_ci_rca_watchdog.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "ci-rca-watchdog" })
}

resource "aws_lambda_permission" "workflow_dispatch_ci_rca_watchdog" {
  statement_id  = "AllowEventBridgeInvokeDispatchCiRcaWatchdog"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_ci_rca_watchdog.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_ci_rca_watchdog" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-ci-rca-watchdog"
  alarm_description   = "The ci-rca-watchdog rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 3600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_ci_rca_watchdog.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired ci-rca-watchdog"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_persona_telemetry_send" {
  name                = "agent-platform-workflow-dispatch-persona-telemetry-send"
  description         = "Start persona-telemetry-send.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(23 * * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch persona-telemetry-send"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_persona_telemetry_send" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_persona_telemetry_send.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "persona-telemetry-send" })
}

resource "aws_lambda_permission" "workflow_dispatch_persona_telemetry_send" {
  statement_id  = "AllowEventBridgeInvokeDispatchPersonaTelemetrySend"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_persona_telemetry_send.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_persona_telemetry_send" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-persona-telemetry-send"
  alarm_description   = "The persona-telemetry-send rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 3600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_persona_telemetry_send.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired persona-telemetry-send"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_security_detector_liveness" {
  name                = "agent-platform-workflow-dispatch-security-detector-liveness"
  description         = "Start security-detector-liveness.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(47 * * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch security-detector-liveness"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_security_detector_liveness" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_security_detector_liveness.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "security-detector-liveness" })
}

resource "aws_lambda_permission" "workflow_dispatch_security_detector_liveness" {
  statement_id  = "AllowEventBridgeInvokeDispatchSecurityDetectorLiveness"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_security_detector_liveness.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_security_detector_liveness" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-security-detector-liveness"
  alarm_description   = "The security-detector-liveness rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 3600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_security_detector_liveness.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired security-detector-liveness"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_telemetry_causal_chain" {
  name                = "agent-platform-workflow-dispatch-telemetry-causal-chain"
  description         = "Start telemetry-causal-chain.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(13 0/6 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch telemetry-causal-chain"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_telemetry_causal_chain" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_causal_chain.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "telemetry-causal-chain" })
}

resource "aws_lambda_permission" "workflow_dispatch_telemetry_causal_chain" {
  statement_id  = "AllowEventBridgeInvokeDispatchTelemetryCausalChain"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_causal_chain.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_telemetry_causal_chain" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-telemetry-causal-chain"
  alarm_description   = "The telemetry-causal-chain rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 21600
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_causal_chain.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired telemetry-causal-chain"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_telemetry_arrival" {
  name                = "agent-platform-workflow-dispatch-telemetry-arrival"
  description         = "Start telemetry-arrival.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(17 0/12 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch telemetry-arrival"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_telemetry_arrival" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_arrival.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "telemetry-arrival" })
}

resource "aws_lambda_permission" "workflow_dispatch_telemetry_arrival" {
  statement_id  = "AllowEventBridgeInvokeDispatchTelemetryArrival"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_arrival.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_telemetry_arrival" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-telemetry-arrival"
  alarm_description   = "The telemetry-arrival rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 43200
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_arrival.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired telemetry-arrival"
  }
}
