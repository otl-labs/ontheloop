# Which policy bootstrap-apply and bootstrap-preview carry (bootstrap_ci_apply.tf holds the roles and policies).

resource "aws_iam_role_policy_attachment" "bootstrap_apply_reads" {
  role       = aws_iam_role.bootstrap_apply.name
  policy_arn = aws_iam_policy.bootstrap_plan_reads.arn
}

resource "aws_iam_role_policy_attachment" "bootstrap_apply_write" {
  role       = aws_iam_role.bootstrap_apply.name
  policy_arn = aws_iam_policy.bootstrap_apply_write.arn
}

resource "aws_iam_role_policy_attachment" "bootstrap_apply_guard" {
  role       = aws_iam_role.bootstrap_apply.name
  policy_arn = aws_iam_policy.bootstrap_apply_guard.arn
}

resource "aws_iam_role_policy_attachment" "bootstrap_preview_reads" {
  role       = aws_iam_role.bootstrap_preview.name
  policy_arn = aws_iam_policy.bootstrap_plan_reads.arn
}

resource "aws_iam_role_policy_attachment" "bootstrap_preview_guard" {
  role       = aws_iam_role.bootstrap_preview.name
  policy_arn = aws_iam_policy.bootstrap_preview_guard.arn
}
