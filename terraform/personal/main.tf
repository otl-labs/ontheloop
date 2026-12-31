# Personal-account platform infrastructure (isolated root module) -- PLAN-public-migration Phase B.
#
# WHY a separate root module: the work-account root (terraform/) points its DEFAULT aws provider
# at the work account and only ~8 of ~137 resources use the aws.platform alias. Applying that root
# against the personal account would try to CREATE ~120 work-account resources. This module holds
# ALL personal-account infra with its OWN provider + state and is the ONLY root applied post-CD.21.
#
# Provisioning profile is agent_platform_admin (PlatformAdmin) -- creates IAM + OIDC, which the
# permissionless agent_platform (PlatformDev) runtime role cannot. Runtime stays agent_platform.
# The account ID is supplied at apply time via the gitignored terraform.personal.tfvars; it is
# never a committed literal (PLAN Step 11b parameterisation invariant).
# Retired-resource state reconciliation for this root is governed by Decision 178 clause 4 (docs/DECISIONS.md).
#
# Draining a retired address never uses `terraform state rm`: a destroy always routes the
# deterministic guard to terraform-apply-sandbox's gated-apply job (the tf-gated-apply human
# approval). Two heal verbs reach it (Decision 183): the push-triggered run from merging a PR that
# touches this root applies the saved, digest-verified plan.bin; a workflow_dispatch
# acknowledge-and-retry run plans fresh at main HEAD and hands that plan.bin to gated-apply through
# the private bucket (tfplan/dispatch/, sha256-verified, the SANDBOX_FRESH_PLAN_ARTIFACT hand-off)
# -- the only path that also clears a red record.
# Reconcile cannot substitute: it replays the saved plan.bin for the red commit, which stops
# rendering once config drops a provider that plan still references.

# Provider, backend and terraform {} blocks live in providers.tf (main-only, Decision 238 cl.3).

# ---------------------------------------------------------------------------
# Data-lake S3 bucket (platform object storage: tfstate, tfplan, convergence
# records, provider mirror, logs)
# ---------------------------------------------------------------------------

# GOTCHA: aws_s3_bucket_notification is a SINGLETON per bucket -- only ONE such resource may target
# aws_s3_bucket.data_lake in this module, or one apply will silently clobber the other's
# configuration. None is declared today; a future data_lake trigger must be the only such resource.
resource "aws_s3_bucket" "data_lake" {
  bucket = local.data_lake_bucket_name

  tags = {
    Name    = "Platform Data Lake"
    Purpose = "Platform object storage - tfstate / plans / convergence records / logs"
  }
}

resource "aws_s3_bucket_versioning" "data_lake" {
  bucket = aws_s3_bucket.data_lake.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data_lake" {
  bucket = aws_s3_bucket.data_lake.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "data_lake" {
  bucket = aws_s3_bucket.data_lake.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "data_lake_https_only" {
  bucket = aws_s3_bucket.data_lake.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyNonHTTPS"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource = [
          aws_s3_bucket.data_lake.arn,
          "${aws_s3_bucket.data_lake.arn}/*"
        ]
        Condition = {
          Bool = {
            "aws:SecureTransport" = "false"
          }
        }
      },
      # Transcript staging fence (Decision 303 cl.2): the bucket policy, not the permissions boundary, fences
      # transcript-staging/ for every principal. Object actions on that prefix only, never a bucket-policy or
      # bucket-configuration action. Residual: an agent PR editing this policy plus the operator's tf-gated-apply
      # approval can drop the fence; code running as the writer role reads staged text (Decision 239 cl.6).
      {
        Sid       = "DenyTranscriptStagingRead"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:GetObject*"
        Resource  = "${aws_s3_bucket.data_lake.arn}/${local.transcript_staging_data_prefix}/*"
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = aws_iam_role.ducklake_telemetry_writer.arn
          }
        }
      },
      {
        Sid       = "DenyTranscriptStagingPut"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject*"
        Resource  = "${aws_s3_bucket.data_lake.arn}/${local.transcript_staging_data_prefix}/*"
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = aws_iam_role.github_ci_persona_verdict.arn
          }
        }
      },
      {
        Sid       = "DenyTranscriptStagingOverwrite"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.data_lake.arn}/${local.transcript_staging_data_prefix}/*"
        Condition = {
          Null = {
            "s3:if-none-match" = "true"
          }
        }
      },
      {
        Sid       = "DenyTranscriptStagingDelete"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:DeleteObject*"
        Resource  = "${aws_s3_bucket.data_lake.arn}/${local.transcript_staging_data_prefix}/*"
        Condition = {
          ArnNotLike = {
            "aws:PrincipalArn" = "arn:aws:iam::${var.account_id}:role/PlatformAdmin"
          }
        }
      }
    ]
  })
}

# ---------------------------------------------------------------------------
# DuckLake data-lake lifecycle (T2.18, PLAN-ducklake-noncurrent-version-reclaim /
# PLAN-smoke-prefix-lifecycle-coverage): sweep noncurrent versions + their now-expired delete
# markers so billed storage reconverges on the listing GcDebtRatio is computed from. Both rules
# are prefix-scoped (trailing slash, from the declared local -- never a retyped literal, so a
# rename of the local cannot silently drop the sweep). The trailing slash is load-bearing:
# local.ducklake_prod_data_prefix is the bare string "ducklake", which also prefix-matches
# "ducklake-neon-smoke/" without it -- the two prefixes must stay separately declared and never
# collapse into one rule. rec-3892's unexplained-deleter RCA (smoke prefix) is resolved (no
# unmodeled deleter; all deletions trace to the smoke gc cron), so the smoke prefix is now
# POSITIVELY covered by a second rule rather than a declared exclusion (rec-3945; see
# TestDataLakeLifecycleGoverned in the companion test module). NO current-version expiration rule
# on either: DuckLake addresses live Parquet by key, never by version id, so an age-based rule
# here would delete data the catalog still references.
#
# A third rule (telemetry-blobs-noncurrent-reclaim) extends the Decision 192 noncurrent-reclaim family to a
# non-DuckLake prefix, the telemetry blob store (T2.36 slice 2a-2). The same justification holds:
# telemetry_transcripts.content_uri addresses a blob by key, never by version id, so noncurrent versions sit
# outside the referenced set and the rule touches no referenced blob. Current blobs never expire, because
# telemetry_transcripts rows reference them by content_uri; orphans are rec-4033's. The window moves with
# SNAPSHOT_RETAIN_DAYS if rec-3870 changes it.
#
# A fifth noncurrent-only rule (lambda-packages-noncurrent-reclaim, rec-4729) covers build packages: superseded build
# output, not data, read by key only.
#
# Two rules expire current versions, each on a hand-off no catalog row references, so expiring them deletes no
# referenced data: transcript-staging-expiry (Decision 303 cl.4) and dispatch-plan-expiry (Decision 158). A
# PlatformAdmin purge of staging leaves a noncurrent version for about one day (no DeleteObjectVersion grant),
# unreadable under the read Deny.
# ---------------------------------------------------------------------------

resource "aws_s3_bucket_lifecycle_configuration" "data_lake" {
  bucket = aws_s3_bucket.data_lake.id

  rule {
    id     = "ducklake-prod-noncurrent-reclaim"
    status = "Enabled"

    filter {
      prefix = "${local.ducklake_prod_data_prefix}/"
    }

    noncurrent_version_expiration {
      # Bound to SNAPSHOT_RETAIN_DAYS (src/common/ducklake_maintenance.py) -- an operator
      # manual-recovery window, not catalog time travel: gc_ops runs after expire_snapshots, so
      # every file it deletes is already outside the snapshot horizon and no read path pins a
      # version id. Cross-checked against the Python constant by TestDataLakeLifecycleGoverned.
      noncurrent_days = 30
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  rule {
    id     = "ducklake-smoke-noncurrent-reclaim"
    status = "Enabled"

    filter {
      prefix = "${local.ducklake_smoke_data_prefix}/"
    }

    noncurrent_version_expiration {
      # Same shape and window as the production rule above -- noncurrent_days stays bound to
      # SNAPSHOT_RETAIN_DAYS for BOTH rules; revisiting the retention window is rec-3870's
      # business, not this one's.
      noncurrent_days = 30
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  rule {
    id     = "telemetry-blobs-noncurrent-reclaim"
    status = "Enabled"

    filter {
      prefix = "${local.telemetry_blob_data_prefix}/"
    }

    noncurrent_version_expiration {
      # Same window as the DuckLake rules, bound to SNAPSHOT_RETAIN_DAYS and cross-checked by
      # TestDataLakeLifecycleGoverned. No current-version expiration: telemetry_transcripts rows reference blobs by key.
      noncurrent_days = 30
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  # Production telemetry catalog data (Decision 230). A sibling of ducklake/, not inside it: the ops catalog's
  # catalog-wide orphan cleanup must never see these files, and the trailing slash keeps this prefix apart from
  # ducklake/ and ducklake-neon-smoke/. Same noncurrent-only shape: DuckLake addresses Parquet by key.
  rule {
    id     = "ducklake-telemetry-noncurrent-reclaim"
    status = "Enabled"

    filter {
      prefix = "${local.ducklake_telemetry_data_prefix}/"
    }

    noncurrent_version_expiration {
      noncurrent_days = 30
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  # Build packages (rec-4729): each main build overwrites the fixed keys under lambda-packages/, and the overwritten
  # copy stays as a noncurrent version. Nothing reads a package by version id (no s3_object_version, no version listing),
  # so those versions expire 30 days after they are overwritten. Current objects never expire here: the fixed keys
  # Terraform's s3_key values name, the per-commit copies an approved apply fetches (rec-7720 owns their expiry) and
  # pull-request uploads. The window is this rule's own and is pinned by test_lambda_packages_retention.py.
  rule {
    id     = "lambda-packages-noncurrent-reclaim"
    status = "Enabled"

    filter {
      prefix = "${local.lambda_packages_data_prefix}/"
    }

    noncurrent_version_expiration {
      noncurrent_days = 30
    }

    expiration {
      expired_object_delete_marker = true
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  # Decision 303 cl.4: staged transcripts expire 7 days after write. The Expiration action also removes a delete marker
  # left as an object's only version (AWS S3 User Guide, "Expiring objects"), so no expired_object_delete_marker here:
  # S3 refuses it beside days.
  rule {
    id     = "transcript-staging-expiry"
    status = "Enabled"

    filter {
      prefix = "${local.transcript_staging_data_prefix}/"
    }

    expiration {
      days = 7
    }

    noncurrent_version_expiration {
      noncurrent_days = 1
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }

  # A stored plan file is readable for the two days its approval may take; a later approval fails closed at the fetch.
  rule {
    id     = "dispatch-plan-expiry"
    status = "Enabled"

    filter {
      prefix = "${local.dispatch_plan_data_prefix}/"
    }

    expiration {
      days = 2
    }

    noncurrent_version_expiration {
      noncurrent_days = 1
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

# ---------------------------------------------------------------------------
# DynamoDB atomic counters (rec/decision ID allocation, Decision 36/37: SSO, no IAM users)
# Seeded ONCE at greenfield ABOVE the work-account max + 1000 margin (Decision 50 collision guard;
# work maxes 2026-05-28: recommendations=944, decisions=81 -> floors 1944/1081). The counter VALUES
# are app-owned runtime state (atomic UpdateItem ADD), deliberately NOT Terraform-managed -- see the
# note below the table resource.
# ---------------------------------------------------------------------------

resource "aws_dynamodb_table" "counters" {
  name         = "agent-platform-counters"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "counter_name"

  attribute {
    name = "counter_name"
    type = "S"
  }

  tags = {
    Purpose = "Atomic sequential counter allocation for agents and executor"
  }
}

# Counter seed items are intentionally NOT Terraform-managed (removed during the PLAN-public-migration
# S3-backend bootstrap, 2026-05-30). aws_dynamodb_table_item manages a row's VALUE -- but current_value
# is mutable runtime state the ops portal increments via atomic UpdateItem ADD on every ID allocation.
# Terraform must not own a value another system mutates: state here is ephemeral (CD applies run from
# fresh containers), so a fresh apply would treat the seed as "to create" and PutItem the stale floor
# over the live counter, resetting it and reusing already-issued IDs. The greenfield seed has done its
# job (counters are live, well past the 1944/1081 floors). The table stays Terraform-managed; the rows
# are app-owned. A NEW environment seeds its floor once out-of-band (e.g. `aws dynamodb put-item`)
# during that environment's bootstrap, not via Terraform.
