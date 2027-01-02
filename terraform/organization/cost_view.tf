# The one place to read the company's AWS spend (rec-7918). AWS's ready-made dashboards show it, so no dashboard is
# declared. The operator reads costs as the cost role, never as OrganizationAdmin or root, so the admin alarms keep their
# meaning. The budget and the anomaly alert cover each member account from the day it joins.
#
# AWS allows one service-level anomaly monitor per account and makes its own when Cost Explorer is first opened, so the
# operator removes that default before the first apply (Decision 252's Updates).
locals {
  cost_reader_role_name = "agent-platform-org-cost-reader"

  deny_cost_view_admin_json = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Deny"
        Action   = ["budgets:*", "ce:*"]
        Resource = "*"
      },
    ]
  })

  budget_alerts = {
    forecast-100 = { type = "FORECASTED", percent = 100 }
    actual-85    = { type = "ACTUAL", percent = 85 }
    actual-100   = { type = "ACTUAL", percent = 100 }
  }
}

resource "aws_iam_role_policy" "cost_view_admin" {
  name   = "agent-platform-org-cost-view-admin"
  role   = aws_iam_role.organization_admin.name
  policy = try(templatefile("${path.module}/policies/cost_view_admin.json.tftpl", local.organization_admin_template_vars), local.deny_cost_view_admin_json)
}

# The apply runs as the role that gains the grant above, and a new inline policy takes some seconds to reach a live session.
resource "terraform_data" "cost_view_grant_settles" {
  input = aws_iam_role_policy.cost_view_admin.id

  provisioner "local-exec" {
    command = "sleep 30"
  }
}

resource "aws_iam_role" "cost_reader" {
  name                 = local.cost_reader_role_name
  max_session_duration = 3600
  assume_role_policy   = try(templatefile("${path.module}/policies/organization_admin_trust.json.tftpl", local.organization_admin_template_vars), local.deny_assume_trust_json)

  depends_on = [terraform_data.cost_view_grant_settles]
}

resource "aws_iam_role_policy" "cost_reader" {
  name   = "agent-platform-org-cost-reader"
  role   = aws_iam_role.cost_reader.name
  policy = try(templatefile("${path.module}/policies/cost_reader.json.tftpl", {}), local.deny_all_policy_json)
}

resource "aws_iam_group_policy" "assume_cost_reader" {
  name   = "agent-platform-org-assume-cost-reader"
  group  = aws_iam_group.org_admin_operators.name
  policy = try(templatefile("${path.module}/policies/assume_cost_reader.json.tftpl", local.organization_admin_template_vars), local.deny_all_policy_json)
}

resource "aws_budgets_budget" "monthly" {
  name         = "agent-platform-org-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = local.budget_alerts
    content {
      comparison_operator        = "GREATER_THAN"
      notification_type          = notification.value.type
      threshold                  = notification.value.percent
      threshold_type             = "PERCENTAGE"
      subscriber_email_addresses = [var.alerts_email]
    }
  }

  depends_on = [terraform_data.cost_view_grant_settles]
}

resource "aws_ce_anomaly_monitor" "services" {
  name              = "agent-platform-org-services"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"

  depends_on = [terraform_data.cost_view_grant_settles]
}

# The threshold follows the budget, so no spend figure is committed.
resource "aws_ce_anomaly_subscription" "daily" {
  name             = "agent-platform-org-anomalies"
  frequency        = "DAILY"
  monitor_arn_list = [aws_ce_anomaly_monitor.services.arn]

  subscriber {
    type    = "EMAIL"
    address = var.alerts_email
  }

  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = [tostring(var.monthly_budget_usd / 10)]
    }
  }
}
