# Weekly and monthly register rows (rec-5972, Decision 297 cl.5): rule, target and permission only. No not-fired alarm: two periods exceed
# CloudWatch's 7-day evaluation cap; a deleted or disabled rule is caught by the hourly terraform-drift run, a dead weekly loop by the
# liveness sensor's 14-day floor and, until rec-5974, the GitHub cron.

resource "aws_cloudwatch_event_rule" "workflow_dispatch_backlog_health" {
  name                = "agent-platform-workflow-dispatch-backlog-health"
  description         = "Start backlog-health.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 10 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch backlog-health"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_backlog_health" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_backlog_health.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "backlog-health" })
}

resource "aws_lambda_permission" "workflow_dispatch_backlog_health" {
  statement_id  = "AllowEventBridgeInvokeDispatchBacklogHealth"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_backlog_health.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_ci_rca_inactivity_sweep" {
  name                = "agent-platform-workflow-dispatch-ci-rca-inactivity-sweep"
  description         = "Start ci-rca-inactivity-sweep.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 6 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch ci-rca-inactivity-sweep"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_ci_rca_inactivity_sweep" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_ci_rca_inactivity_sweep.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "ci-rca-inactivity-sweep" })
}

resource "aws_lambda_permission" "workflow_dispatch_ci_rca_inactivity_sweep" {
  statement_id  = "AllowEventBridgeInvokeDispatchCiRcaInactivitySweep"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_ci_rca_inactivity_sweep.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_codeql" {
  name                = "agent-platform-workflow-dispatch-codeql"
  description         = "Start codeql.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 6 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch codeql"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_codeql" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_codeql.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "codeql" })
}

resource "aws_lambda_permission" "workflow_dispatch_codeql" {
  statement_id  = "AllowEventBridgeInvokeDispatchCodeql"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_codeql.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_dedup_probe" {
  name                = "agent-platform-workflow-dispatch-dedup-probe"
  description         = "Start dedup-probe.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 9 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch dedup-probe"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_dedup_probe" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_dedup_probe.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "dedup-probe" })
}

resource "aws_lambda_permission" "workflow_dispatch_dedup_probe" {
  statement_id  = "AllowEventBridgeInvokeDispatchDedupProbe"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_dedup_probe.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_dependabot_stranded" {
  name                = "agent-platform-workflow-dispatch-dependabot-stranded"
  description         = "Start dependabot-stranded.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 8 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch dependabot-stranded"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_dependabot_stranded" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_dependabot_stranded.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "dependabot-stranded" })
}

resource "aws_lambda_permission" "workflow_dispatch_dependabot_stranded" {
  statement_id  = "AllowEventBridgeInvokeDispatchDependabotStranded"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_dependabot_stranded.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_derived_list_scan" {
  name                = "agent-platform-workflow-dispatch-derived-list-scan"
  description         = "Start derived-list-scan.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(17 6 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch derived-list-scan"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_derived_list_scan" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_derived_list_scan.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "derived-list-scan" })
}

resource "aws_lambda_permission" "workflow_dispatch_derived_list_scan" {
  statement_id  = "AllowEventBridgeInvokeDispatchDerivedListScan"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_derived_list_scan.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_ghas_probe" {
  name                = "agent-platform-workflow-dispatch-ghas-probe"
  description         = "Start ghas-probe.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 7 ? * MON *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch ghas-probe"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_ghas_probe" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_ghas_probe.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "ghas-probe" })
}

resource "aws_lambda_permission" "workflow_dispatch_ghas_probe" {
  statement_id  = "AllowEventBridgeInvokeDispatchGhasProbe"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_ghas_probe.arn
}

resource "aws_cloudwatch_event_rule" "workflow_dispatch_cost_reconciliation" {
  name                = "agent-platform-workflow-dispatch-cost-reconciliation"
  description         = "Start cost-reconciliation.yml on main through the workflow dispatcher (Decision 267)"
  schedule_expression = "cron(0 6 4 * ? *)"
  state               = { sandbox = "ENABLED", sit = "DISABLED" }[var.environment]

  tags = {
    Name = "Workflow Dispatch cost-reconciliation"
  }
}

resource "aws_cloudwatch_event_target" "workflow_dispatch_cost_reconciliation" {
  rule      = aws_cloudwatch_event_rule.workflow_dispatch_cost_reconciliation.name
  target_id = "workflow-dispatcher"
  arn       = aws_lambda_function.workflow_dispatcher.arn
  input     = jsonencode({ schedule = "cost-reconciliation" })
}

resource "aws_lambda_permission" "workflow_dispatch_cost_reconciliation" {
  statement_id  = "AllowEventBridgeInvokeDispatchCostReconciliation"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.workflow_dispatcher.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.workflow_dispatch_cost_reconciliation.arn
}
