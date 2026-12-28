# Daily register rows (rec-5972, Decision 297 cl.5): same four-block form as the sub-daily file, two-day not-fired window.

resource "aws_cloudwatch_event_rule" "workflow_dispatch_decision_census" {
  name                = "agent-platform-workflow-dispatch-decision-census"
  description         = "Start decision-census.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(43 0 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch decision-census"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_decision_census" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_decision_census.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "decision-census" })
}

resource "aws_lambda_permission" "workflow_dispatch_decision_census" {
  statement_id  = "AllowEventBridgeInvokeDispatchDecisionCensus"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_decision_census.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_decision_census" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-decision-census"
  alarm_description   = "The decision-census rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 86400
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_decision_census.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired decision-census"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_feedback_loop" {
  name                = "agent-platform-workflow-dispatch-feedback-loop"
  description         = "Start feedback-loop.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(17 0 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch feedback-loop"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_feedback_loop" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_feedback_loop.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "feedback-loop" })
}

resource "aws_lambda_permission" "workflow_dispatch_feedback_loop" {
  statement_id  = "AllowEventBridgeInvokeDispatchFeedbackLoop"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_feedback_loop.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_feedback_loop" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-feedback-loop"
  alarm_description   = "The feedback-loop rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 86400
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_feedback_loop.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired feedback-loop"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_telemetry_golden_replay" {
  name                = "agent-platform-workflow-dispatch-telemetry-golden-replay"
  description         = "Start telemetry-golden-replay.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(23 0 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch telemetry-golden-replay"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_telemetry_golden_replay" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_golden_replay.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "telemetry-golden-replay" })
}

resource "aws_lambda_permission" "workflow_dispatch_telemetry_golden_replay" {
  statement_id  = "AllowEventBridgeInvokeDispatchTelemetryGoldenReplay"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_golden_replay.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_telemetry_golden_replay" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-telemetry-golden-replay"
  alarm_description   = "The telemetry-golden-replay rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 86400
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_golden_replay.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired telemetry-golden-replay"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_telemetry_verification" {
  name                = "agent-platform-workflow-dispatch-telemetry-verification"
  description         = "Start telemetry-verification.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(41 0 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch telemetry-verification"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_telemetry_verification" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_verification.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "telemetry-verification" })
}

resource "aws_lambda_permission" "workflow_dispatch_telemetry_verification" {
  statement_id  = "AllowEventBridgeInvokeDispatchTelemetryVerification"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_verification.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_telemetry_verification" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-telemetry-verification"
  alarm_description   = "The telemetry-verification rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 86400
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_telemetry_verification.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired telemetry-verification"
  }
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_terraform_bootstrap_apply" {
  name                = "agent-platform-workflow-dispatch-terraform-bootstrap-apply"
  description         = "Start terraform-bootstrap-apply.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(51 0 * * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch terraform-bootstrap-apply"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_terraform_bootstrap_apply" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_terraform_bootstrap_apply.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "terraform-bootstrap-apply" })
}

resource "aws_lambda_permission" "workflow_dispatch_terraform_bootstrap_apply" {
  statement_id  = "AllowEventBridgeInvokeDispatchTerraformBootstrapApply"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_terraform_bootstrap_apply.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_dispatch_not_fired_terraform_bootstrap_apply" {
  alarm_name          = "agent-platform-workflow-dispatch-not-fired-terraform-bootstrap-apply"
  alarm_description   = "The terraform-bootstrap-apply rule did not fire within its window; the GitHub cron fallback still runs (Decision 267)."
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 2
  metric_name         = "TriggeredRules"
  namespace           = "AWS/Events"
  period              = 86400
  statistic           = "Sum"
  threshold           = 1
  treat_missing_data  = "breaching"

  dimensions = {
    RuleName = aws_cloudwatch_event_rule.workflow_dispatch_terraform_bootstrap_apply.name
  }

  actions_enabled = local.workflow_dispatch_production
  alarm_actions   = [aws_sns_topic.alerts.arn]

  tags = {
    Name = "Workflow Dispatch Not Fired terraform-bootstrap-apply"
  }
}
