# github_ci_apply authority-budget boundary policy -- split from github_ci_apply.tf
# (Decision 166 terraform-class grandfather drain, PLAN-terraform-decompose-oidc-rename).
#
# rec-2793 (DEP-01 anti-recurrence), extended to the boundary document: hoisted out of the
# aws_iam_policy resource's inline `policy = jsonencode({...})` attribute so the lifecycle
# precondition below can self-reference the rendered JSON (a precondition cannot reference `self` --
# that is postcondition-only).
locals {
  github_ci_apply_boundary_policy_json = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Permissive Allow on the data-plane services the bounded roles use. A boundary is a ceiling: it cannot grant more
        # than the identity policy allows. It holds IAM reads only, so no carrier can write IAM whatever its own policy
        # says; the CI apply role, the one role that writes IAM, carries github_ci_apply_role_boundary.tf instead.
        Sid    = "DataPlaneAllow"
        Effect = "Allow"
        Action = [
          "s3:*",
          "glue:*",
          "dynamodb:*",
          "lambda:*",
          "logs:*",
          "events:*",
          "sns:*",
          "cloudwatch:*",
          "secretsmanager:*",
          "ssm:*",
          "iam:GetRole",
          "iam:GetRolePolicy",
          "iam:ListRolePolicies",
          "iam:ListAttachedRolePolicies",
          "iam:GetOpenIDConnectProvider",
          "iam:ListInstanceProfilesForRole",
        ]
        Resource = ["*"]
      },
      {
        # URL-only invariant (Decision 213 cl.1). A handler that trusts requestContext.authorizer.iam is safe
        # only while every non-URL path to it is closed, so the three statements here and below close those
        # paths for the DuckLake writer, reader and every telemetry function, the content reader included. Each
        # prefix (writer*, reader*, telemetry-*) covers its function and every qualifier and widens a Deny only to a
        # future function of that prefix; the account segment is * and the region is kept (Decision 270 cl.4).
        # lambda:InvokedViaFunctionUrl is false on a direct call and
        # true through the Function URL (live-verified 2026-10-06); BoolIfExists also denies a call that
        # carries no such key at all.
        Sid    = "DenyDuckLakeDirectInvoke"
        Effect = "Deny"
        Action = [
          "lambda:InvokeFunction",
          "lambda:InvokeAsync"
        ]
        Resource = [
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-writer*",
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-reader*",
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-telemetry-*",
        ]
        Condition = {
          BoolIfExists = {
            "lambda:InvokedViaFunctionUrl" = "false"
          }
        }
      },
      {
        # A boundary cannot see service principals, so the resource-policy path is denied at its control
        # point: no bounded identity, the CI apply role included, may grant a service principal or another
        # account a way in that bypasses the Function URL. Both generations of the API are named: Add and
        # RemovePermission edit one statement, while PutResourcePolicy and DeleteResourcePolicy replace or
        # drop the whole function policy. Unconditioned on purpose.
        Sid    = "DenyDuckLakeResourcePolicyEdit"
        Effect = "Deny"
        Action = [
          "lambda:AddPermission",
          "lambda:RemovePermission",
          "lambda:PutResourcePolicy",
          "lambda:DeleteResourcePolicy"
        ]
        Resource = [
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-writer*",
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-reader*",
          "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-telemetry-*",
        ]
      },
      {
        # Event source mappings are the third non-URL path: a mapping makes the Lambda service itself invoke
        # the function, outside any identity check. CreateEventSourceMapping has no function resource to
        # name, so the Deny sits on the wildcard and is keyed on lambda:FunctionArn. PlatformAdmin and root
        # are outside this boundary by design (Decision 144 cl.3) and remain the trusted operators.
        Sid    = "DenyDuckLakeEventSourceMapping"
        Effect = "Deny"
        Action = [
          "lambda:CreateEventSourceMapping",
          "lambda:UpdateEventSourceMapping"
        ]
        Resource = ["*"]
        Condition = {
          ArnLike = {
            "lambda:FunctionArn" = [
              "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-writer*",
              "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-reader*",
              "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-telemetry-*",
            ]
          }
        }
      },
      {
        # Decision 255 cl.2: no bounded identity creates, changes, redeploys or deletes any API Gateway resource,
        # the account's CloudWatch role setting included. The ceiling holds no apigateway action today; this keeps a
        # later widening from reaching the DuckLake API. GET stays outside.
        Sid      = "DenyApiGatewayWrite"
        Effect   = "Deny"
        Action   = ["apigateway:DELETE", "apigateway:P*"]
        Resource = "*"
      },
      {
        # Decision 230 cl.5: the production telemetry catalog's data prefix and its blob root are reachable only by
        # the roles that serve or maintain that catalog. PlatformDev and the CI roles carry this boundary, so their
        # bucket-wide S3 grants are fenced here without an identity-side edit. The roles may not exist yet, which
        # IAM accepts.
        Sid    = "DenyTelemetryProdPrefixIO"
        Effect = "Deny"
        Action = [
          "s3:GetObject",
          "s3:GetObjectVersion",
          "s3:PutObject",
          "s3:DeleteObject"
        ]
        Resource = [
          "${local.data_lake_bucket_arn}/ducklake-telemetry/*",
          "${local.data_lake_bucket_arn}/telemetry-blobs/ducklake_telemetry/*"
        ]
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = [
              "arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-telemetry-writer",
              "arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-telemetry-reader",
              "arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-maintenance",
              "arn:aws:iam::${var.account_id}:role/telemetry-content-reader"
            ]
          }
        }
      },
      {
        # Presigned PUTs execute as the signing role, so only the writer and its smoke twin may put a blob.
        Sid      = "DenyTelemetryBlobPut"
        Effect   = "Deny"
        Action   = ["s3:PutObject"]
        Resource = ["${local.data_lake_bucket_arn}/telemetry-blobs/*"]
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = [
              "arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-telemetry-writer",
              "arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-telemetry-writer-smoke"
            ]
          }
        }
      },
      {
        # The blob sweep is a plain DeleteObject from the admin maintenance role; the bucket's noncurrent
        # lifecycle reclaims the bytes.
        Sid      = "DenyTelemetryBlobDelete"
        Effect   = "Deny"
        Action   = ["s3:DeleteObject"]
        Resource = ["${local.data_lake_bucket_arn}/telemetry-blobs/*"]
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = ["arn:aws:iam::${var.account_id}:role/agent-platform-ducklake-maintenance"]
          }
        }
      },
      {
        # No bounded identity deletes an object version of telemetry data, so the lifecycle is the only reclaimer.
        Sid    = "DenyTelemetryVersionDelete"
        Effect = "Deny"
        Action = ["s3:DeleteObjectVersion"]
        Resource = [
          "${local.data_lake_bucket_arn}/telemetry-blobs/*",
          "${local.data_lake_bucket_arn}/ducklake-telemetry/*"
        ]
      },
      {
        # The CI branch and CI PR roles are reached by agents without review (agent pushes, pull_request jobs) and
        # never need Terraform state, saved plans or review transcripts, so they may not read, overwrite or delete
        # them. The branch role's inline Deny is removable by an auto-applied PR; this admin-held copy is not
        # (Decision 143 cl.1, rec-4645). The condition leaves the apply role, planner, PlatformDev and every other
        # carrier of this shared boundary untouched.
        Sid    = "DenyCiAgentRoleStatePlanAndTranscriptIO"
        Effect = "Deny"
        Action = [
          "s3:GetObject",
          "s3:GetObjectVersion",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:DeleteObjectVersion"
        ]
        Resource = [
          "${local.data_lake_bucket_arn}/tfstate/*",
          "${local.data_lake_bucket_arn}/tfplan/*",
          "${local.data_lake_bucket_arn}/ci-rca-evidence/review-transcripts/*"
        ]
        Condition = {
          ArnLike = {
            "aws:PrincipalArn" = [
              "arn:aws:iam::${var.account_id}:role/agent-platform-github-ci-branch",
              "arn:aws:iam::${var.account_id}:role/agent-platform-github-ci-pr"
            ]
          }
        }
      },
      {
        # Decision 239 cl.5 as amended by Decision 270 cl.3: no boundary carrier creates, deletes, publishes, puts,
        # tags or updates anything on the content reader or its qualifiers; the deploy role (telemetry-content-deploy) is
        # boundary-free, so this never refuses it. A and R (permissions) are in DenyDuckLakeResourcePolicyEdit; reads and
        # invokes match none of the five families.
        Sid      = "DenyTelemetryContentChange"
        Effect   = "Deny"
        Action   = ["lambda:C*", "lambda:D*", "lambda:P*", "lambda:T*", "lambda:U*"]
        Resource = "arn:aws:lambda:${var.aws_region}:*:function:agent-platform-ducklake-telemetry-content*"
      },
      {
        # Decision 273: the verdict App's private key is read by one role only. Refuses every other carrier the value
        # read; the account is * (the byte-saving form). Outside the agent merge loop: the boundary is in the protected
        # set (Decision 257 cl.3).
        Sid      = "DenyVerdictAppKeyRead"
        Effect   = "Deny"
        Action   = "ssm:GetParameter*"
        Resource = "arn:aws:ssm:${var.aws_region}:*:parameter/secret/agent-platform-persona-verdict-app-key"
        Condition = {
          ArnNotLike = { "aws:PrincipalArn" = "arn:aws:iam::*:role/agent-platform-github-ci-persona-verdict-app" }
        }
      },
      {
        # Decision 273 Update: by-path reads are refused on every resource to every carrier; no narrower ARN covers the root.
        Sid      = "DenyParameterByPathRead"
        Effect   = "Deny"
        Action   = "ssm:GetParametersByPath"
        Resource = "*"
      }
    ]
  })
}

resource "aws_iam_policy" "github_ci_apply_boundary" {
  name        = "agent-platform-github-ci-apply-boundary"
  description = "Authority budget for github_ci_apply: permissive data-plane Allow + IAM escalation Deny (CD.35 Wave 4 / T2.23)."
  policy      = local.github_ci_apply_boundary_policy_json

  # The apply role moves to its own boundary before this one stops allowing IAM writes, so it never lacks its ceiling.
  depends_on = [aws_iam_role.github_ci_apply]

  lifecycle {
    precondition {
      # rec-2793, applied to the boundary document: AWS excludes whitespace from the 6,144 B
      # customer-managed-policy limit (distinct from the 10,240 B inline-policy limit), so measure
      # the WHITESPACE-STRIPPED/minified rendering -- a raw whitespace-inclusive length() here
      # false-fails on the indented HCL rendering of a document that deploys fine minified. A
      # LimitExceeded is invisible to `terraform plan` and surfaces only at apply.
      condition     = length(jsonencode(jsondecode(local.github_ci_apply_boundary_policy_json))) <= 6144
      error_message = "github_ci_apply boundary policy exceeds the 6,144 B managed-policy limit (whitespace-stripped measure, rec-2793). Trim grants -- never raise the constant; it is an AWS hard limit."
    }
  }
}
