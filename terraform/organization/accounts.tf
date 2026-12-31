# rec-5065 imports PROD's membership; rec-5064's SIT account is declared here.
# The account exists already, so it is only ever imported: the sitting scripts pass its live id once it is a member of this
# Organization (rec-7725). With no id the count is 0, so no apply can create a second SIT account.
import {
  for_each = var.sit_account_id == "" ? toset([]) : toset([var.sit_account_id])
  to       = aws_organizations_account.sit[0]
  id       = each.value
}

resource "aws_organizations_account" "sit" {
  count = var.sit_account_id == "" ? 0 : 1

  name                       = "SIT"
  email                      = var.sit_account_email
  parent_id                  = aws_organizations_organizational_unit.sit.id
  role_name                  = "OrganizationAccountAccessRole"
  iam_user_access_to_billing = "DENY"
  close_on_deletion          = false

  depends_on = [
    aws_organizations_policy_attachment.baseline_sit,
    aws_iam_organizations_features.this,
  ]

  lifecycle {
    prevent_destroy = true
    # Provider v5.100.0 reads neither back and both are ForceNew, so an edit or import can never plan a replace.
    ignore_changes = [role_name, iam_user_access_to_billing]
  }
}
