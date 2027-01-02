# github_ci_apply role + authority budget (CD.35 Wave 4 / T2.23 / Decisions 92, 94).
#
# Migrated from terraform/personal/oidc.tf:
#   - aws_iam_role.github_ci_apply (permissions_boundary now attached)
#   - aws_iam_role_policy.github_ci_apply (self-grant break + rec-2079 consolidation + rec-2305 style)
#
# New in this root:
#   - aws_iam_policy.github_ci_apply_boundary (the authority budget)
#
# The OIDC provider and branch/pr/plan roles stay in terraform/personal/oidc.tf.
# The trust references the OIDC provider as a literal ARN (no cross-root resource reference).

locals {
  # PRE-STAGED STATE (Decision 218 / PLAN-oidc-owner-segment-prestage): mirrors
  # terraform/personal/oidc.tf's local.github_repos -- the current segment plus, additively, the
  # otl-labs/ontheloop target segment. This list MUST stay identical to terraform/personal's; the
  # two roots cannot reference each other, so agreement is enforced by
  # tests/checks/iam_tf/test_oidc_trust_slug_invariants.py and validate_github_org_transfer.
  #
  # CONTRACTED STEADY STATE (history, Decision 172 / PLAN-oidc-trust-contraction-closure): the
  # dual-slug transition (Decision 171 / PLAN-repo-rename-relicense) ended when both pre-rename
  # name-only entries, unmintable post-rename, were removed with live proof.
  #
  # IMMUTABLE-SUBJECT ENTRY (Decision 172): mirrors terraform/personal/oidc.tf's entry -- a repo
  # SEGMENT "OWNER@OWNER-ID/REPO@REPO-ID", never a "repo:"-prefixed literal (this root's two sub
  # sites below already render "repo:${repo}:<suffix>"). GitHub applies the immutable numeric-id
  # subject to any repo renamed/transferred after 2026-07-15; theseus renamed at
  # 2026-08-15T12:55:57Z and now presents ONLY this shape. Decision 172 point 2's pre-stage
  # playbook adds a future name's immutable entry to this list ADDITIVELY, BEFORE the rename
  # lands; never remove an entry without live proof of the replacement first.
  github_repos = [
    "benjamin-blake@217728084/theseus@1252427466",
    "otl-labs@330441623/ontheloop@1252427466",
  ]
}

# Adopt the live role + inline policy without recreate.
import {
  id = "agent-platform-github-ci-apply"
  to = aws_iam_role.github_ci_apply
}

import {
  id = "agent-platform-github-ci-apply:agent-platform-github-ci-apply"
  to = aws_iam_role_policy.github_ci_apply
}

resource "aws_iam_role" "github_ci_apply" {
  name                 = "agent-platform-github-ci-apply"
  description          = "GitHub Actions sandbox apply (Decisions 77, 94): refs/heads/main and environment:tf-gated-apply via OIDC"
  permissions_boundary = aws_iam_policy.github_ci_apply_role_boundary.arn

  # Decision 277 cl.1 as updated: only a job in the tf-gated-apply Environment assumes this role, after its required
  # reviewer approves. GitHub sets such a job's sub to repo:<OWNER@ID/REPO@ID>:environment:tf-gated-apply (the env claim
  # REPLACES the ref claim); a repository renamed after 2026-07-15 mints only the immutable OWNER@ID/REPO@ID shape
  # (Decision 172). A job on main without that Environment is refused.
  # The OIDC provider stays in terraform/personal/; trust references its ARN as a literal
  # (no cross-root resource reference).
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Federated = "arn:aws:iam::${var.account_id}:oidc-provider/token.actions.githubusercontent.com"
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            # Exact-match list (StringEquals with an array = OR of exact values; NOT a wildcard).
            # Flatten over local.github_repos so the Environment subject is trusted for EVERY segment (current and
            # pre-staged target). No branch, tag or pull request subject belongs here.
            "token.actions.githubusercontent.com:sub" = flatten([
              for repo in local.github_repos : [
                "repo:${repo}:environment:tf-gated-apply"
              ]
            ])
          }
        }
      }
    ]
  })
}
