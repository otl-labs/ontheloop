#!/usr/bin/env python3
"""Per-root policy rows for the trusted-plan HCL screen.

Decision 238 cl.3; PLAN-trusted-plan-github-root (rec-4638).

Stdlib-only and code-owned: the one place each screened Terraform root's constants live. terraform_hcl_screen.py and
trusted_plan_overlay.py read a row by its root path; an unknown root has no row and is refused. Adding a resource type,
function, import variable, open variable, readable attribute or fixed statement to a row is a code-owned edit that lands
before the HCL needing it.
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_ROOT = "terraform/personal"


@dataclass(frozen=True)
class Policy:
    root: str
    main_only_files: frozenset[str]
    data_types: frozenset[str]
    resource_types: frozenset[str]
    functions: frozenset[str]
    validation_only_functions: frozenset[str]
    file_paths: frozenset[str]
    top_level_blocks: frozenset[str]
    backstop_providers: frozenset[str]
    imports_allowed: bool
    import_id_vars: frozenset[str]
    config_files: tuple[str, ...]
    open_variables: frozenset[str]  # input variables any expression may read; every other one is protected
    index_variables: frozenset[str]  # the open variables that may be an index key
    readable: frozenset[str]  # type.attribute reads beyond arn, id and name; data types list every read
    fixed_statements: tuple[tuple[str, str, str], ...]  # block, argument, expression: may read protected values


_CATALOG_DSN = """format(
    "postgresql://%s:%s@%s/%s?sslmode=require", # pragma: allowlist secret -- format template, not a literal credential
    neon_role.ducklake_ops.name,
    neon_role.ducklake_ops.password,
    neon_project.ducklake_catalog.database_host,
    neon_database.ducklake_ops.name,
  )"""
_CATALOG_DSN_DOCUMENT = """jsonencode({
    dsn         = local.ducklake_neon_dsn
    host        = neon_project.ducklake_catalog.database_host
    dbname      = neon_database.ducklake_ops.name
    username    = neon_role.ducklake_ops.name
    password    = neon_role.ducklake_ops.password
    sslmode     = "require"
    meta_schema = "ducklake_ops"
  })"""

_PERSONAL = Policy(
    root="terraform/personal",
    main_only_files=frozenset({"providers.tf", ".terraform.lock.hcl", "backend-sandbox.hcl"}),
    data_types=frozenset({"aws_iam_policy_document"}),
    resource_types=frozenset(
        {
            "aws_cloudwatch_event_rule",
            "aws_cloudwatch_event_target",
            "aws_cloudwatch_log_group",
            "aws_cloudwatch_metric_alarm",
            "aws_dynamodb_table",
            "aws_iam_openid_connect_provider",
            "aws_iam_role",
            "aws_iam_role_policy",
            "aws_lambda_function",
            "aws_lambda_function_url",
            "aws_lambda_layer_version",
            "aws_lambda_permission",
            "aws_s3_bucket",
            "aws_s3_bucket_lifecycle_configuration",
            "aws_s3_bucket_notification",
            "aws_s3_bucket_policy",
            "aws_s3_bucket_public_access_block",
            "aws_s3_bucket_server_side_encryption_configuration",
            "aws_s3_bucket_versioning",
            "aws_secretsmanager_secret",
            "aws_secretsmanager_secret_version",
            "aws_sns_topic",
            "aws_sns_topic_subscription",
            "aws_ssm_parameter",
            "neon_database",
            "neon_project",
            "neon_role",
        }
    ),
    functions=frozenset(
        {"jsonencode", "jsondecode", "yamldecode", "flatten", "try", "can", "length", "regex", "format", "ceil", "file"}
    ),
    validation_only_functions=frozenset({"regex", "can"}),
    file_paths=frozenset(
        {
            "${path.module}/../../config/feature_flags.yaml",
            "${path.module}/../../config/lambda/ducklake/version.yaml",
        }
    ),
    top_level_blocks=frozenset({"resource", "data", "locals", "variable", "output", "moved", "removed"}),
    backstop_providers=frozenset({"aws", "neon"}),
    imports_allowed=False,
    import_id_vars=frozenset(),
    config_files=("config/feature_flags.yaml", "config/lambda/ducklake/version.yaml"),
    open_variables=frozenset(
        {
            "account_id",
            "aws_region",
            "ducklake_maintenance_reserved_concurrency",
            "ducklake_maintenance_smoke_reserved_concurrency",
            "environment",
            "neon_region_id",
        }
    ),
    index_variables=frozenset({"environment"}),
    readable=frozenset(
        {
            "aws_lambda_function.function_name",
            "aws_lambda_function.timeout",
            "aws_lambda_function_url.function_url",
            "aws_s3_bucket.bucket",
            "data.aws_iam_policy_document.json",
            "neon_project.database_host",
            "neon_project.default_branch_id",
        }
    ),
    fixed_statements=(
        ("locals", "ducklake_neon_dsn", _CATALOG_DSN),
        ("locals", "ducklake_neon_dsn_document", _CATALOG_DSN_DOCUMENT),
        ("resource.aws_ssm_parameter.ducklake_neon_catalog_dsn", "value", "local.ducklake_neon_dsn_document"),
        ("resource.neon_project.ducklake_catalog", "org_id", "var.neon_org_id"),
        ("resource.aws_sns_topic_subscription.company_alerts_email", "endpoint", "var.company_alerts_email"),
        ("resource.aws_sns_topic_subscription.alerts_email", "endpoint", "var.alerts_email"),
    ),
)

_GITHUB = Policy(
    root="terraform/github",
    main_only_files=frozenset({"main.tf", ".terraform.lock.hcl"}),
    data_types=frozenset(),
    resource_types=frozenset(
        {
            "github_actions_repository_permissions",
            "github_repository",
            "github_repository_collaborator",
            "github_repository_environment",
            "github_repository_environment_deployment_policy",
            "github_repository_ruleset",
            "github_workflow_repository_permissions",
        }
    ),
    functions=frozenset({"list", "length"}),
    validation_only_functions=frozenset({"length"}),
    file_paths=frozenset(),
    top_level_blocks=frozenset({"resource", "data", "locals", "variable", "output", "moved", "removed", "import"}),
    backstop_providers=frozenset({"github"}),
    imports_allowed=True,
    import_id_vars=frozenset({"repository_name", "main_protection_ruleset_id", "tf_trusted_plan_main_policy_id"}),
    config_files=(),
    open_variables=frozenset(
        {
            "admin_bypass_actor_id",
            "gated_apply_reviewer_user_ids",
            "github_owner",
            "main_protection_ruleset_id",
            "repository_name",
            "tf_trusted_plan_main_policy_id",
        }
    ),
    index_variables=frozenset(),
    readable=frozenset({"github_repository_environment.environment"}),
    fixed_statements=(),
)

POLICIES: dict[str, Policy] = {_PERSONAL.root: _PERSONAL, _GITHUB.root: _GITHUB}


def get(root: str) -> Policy | None:
    return POLICIES.get(root)


def default() -> Policy:
    return _PERSONAL
