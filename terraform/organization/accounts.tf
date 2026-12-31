# rec-5065 imports PROD's membership; rec-5064's SIT account is declared here.
# count stays 0 until rec-7725 imports the existing account: without the import an apply would create a second one.
resource "aws_organizations_account" "sit" {
  count = 0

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
