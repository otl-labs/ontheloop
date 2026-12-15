"""Decision 303 standing guard: the data-lake bucket policy fences transcript-staging/ (rec-6081).

Four inline Deny statements in aws_s3_bucket_policy.data_lake_https_only fence reads to the telemetry writer, puts to the
persona-verdict role (with If-None-Match), and deletes to PlatformAdmin; two role-policy statements grant exactly the put
and the get. Each predicate returns a problem list so its red cases drive the real predicate on synthetic HCL.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.checks.iam_tf._ci_platform_role_iam import _hcl_statement_blocks, _jsonencode_statement_blocks
from tests.checks.iam_tf._platform_security_hcl import _resource_body, _strip_comments

_ROOT = Path(__file__).resolve().parents[3]
_PERSONAL = _ROOT / "terraform" / "personal"
_MAIN = _PERSONAL / "main.tf"
_LOCALS = _PERSONAL / "ducklake_lambdas.tf"
_PERSONA_ROLE = _PERSONAL / "oidc_persona_verdict_role.tf"
_WRITER_ROLE = _PERSONAL / "ducklake_telemetry_writer.tf"

_BUCKET_ARN = "${aws_s3_bucket.data_lake.arn}"
_ROOT_PREFIX = "${local.transcript_staging_data_prefix}"
_ROOT_RESOURCE = f'"{_BUCKET_ARN}/{_ROOT_PREFIX}/*"'
_PERSONA_RESOURCE = f'"{_BUCKET_ARN}/${{local.transcript_staging_persona_verdict_prefix}}/*"'
_PREFIX_LOCALS = ("transcript_staging_data_prefix", "transcript_staging_persona_verdict_prefix")
_DENIES = {
    "DenyTranscriptStagingRead": (
        '"s3:GetObject*"',
        "ArnNotLike",
        '"aws:PrincipalArn"',
        "aws_iam_role.ducklake_telemetry_writer.arn",
    ),
    "DenyTranscriptStagingPut": (
        '"s3:PutObject*"',
        "ArnNotLike",
        '"aws:PrincipalArn"',
        "aws_iam_role.github_ci_persona_verdict.arn",
    ),
    "DenyTranscriptStagingOverwrite": ('"s3:PutObject"', "Null", '"s3:if-none-match"', '"true"'),
    "DenyTranscriptStagingDelete": (
        '"s3:DeleteObject*"',
        "ArnNotLike",
        '"aws:PrincipalArn"',
        '"arn:aws:iam::${var.account_id}:role/PlatformAdmin"',
    ),
}
_POLICY_RESOURCE = ("aws_s3_bucket_policy", "data_lake_https_only")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _field(body: str, name: str) -> str | None:
    match = re.search(rf"^\s*{name}\s*=\s*(\[[^\]]*\]|\"[^\"\n]*\"|[^\s{{]+)", body, re.M)
    return match.group(1) if match else None


def _bucket_policy_statements(main_text: str) -> dict[str, str]:
    body = _resource_body(_strip_comments(main_text), *_POLICY_RESOURCE)
    assert body is not None, "bucket policy resource not found"
    out: dict[str, str] = {}
    for block in _jsonencode_statement_blocks(body):
        sid = _field(block, "Sid")
        out[sid.strip('"') if sid else ""] = block
    return out


def _condition(block: str) -> tuple[str, str, str] | None:
    match = re.search(r'Condition\s*=\s*\{\s*(\w+)\s*=\s*\{\s*("[^"]+")\s*=\s*([^\n]+?)\s*\}\s*\}', block, re.S)
    return (match.group(1), match.group(2), match.group(3)) if match else None


def deny_problems(main_text: str) -> list[str]:
    statements = _bucket_policy_statements(main_text)
    problems: list[str] = []
    want = ["DenyNonHTTPS", *_DENIES]
    if list(statements) != want:
        problems.append(f"bucket policy Sids are {list(statements)}, expected {want}")
    https = statements.get("DenyNonHTTPS", "")
    if _field(https, "Action") != '"s3:*"' or "aws:SecureTransport" not in https:
        problems.append("DenyNonHTTPS changed")
    for sid, (action, op, key, value) in _DENIES.items():
        block = statements.get(sid)
        if block is None:
            continue
        if _field(block, "Effect") != '"Deny"':
            problems.append(f"{sid} is not a Deny")
        if _field(block, "Principal") != '"*"':
            problems.append(f"{sid} Principal is not *")
        if _field(block, "Action") != action:
            problems.append(f"{sid} Action is {_field(block, 'Action')}")
        if _field(block, "Resource") != _ROOT_RESOURCE:
            problems.append(f"{sid} Resource is {_field(block, 'Resource')}")
        if _condition(block) != (op, key, value):
            problems.append(f"{sid} Condition is {_condition(block)}")
    return problems


def persona_put_problems(role_text: str, main_text: str) -> list[str]:
    blocks = [b for b in _hcl_statement_blocks(_strip_comments(role_text)) if "transcript_staging" in b]
    problems = [] if len(blocks) == 1 else [f"expected one persona staging statement, found {len(blocks)}"]
    for block in blocks[:1]:
        if _field(block, "sid") != '"TranscriptStagingPut"':
            problems.append("persona staging statement is not TranscriptStagingPut")
        if _field(block, "effect") != '"Allow"':
            problems.append("TranscriptStagingPut is not an Allow")
        if _field(block, "actions") != '["s3:PutObject"]':
            problems.append(f"TranscriptStagingPut actions are {_field(block, 'actions')}")
        if _field(block, "resources") != f"[{_PERSONA_RESOURCE}]":
            problems.append(f"TranscriptStagingPut resources are {_field(block, 'resources')}")
        if re.search(r"^\s*(not_actions|not_resources|condition|principals)\b", block, re.M):
            problems.append("TranscriptStagingPut carries an extra attribute")
    put = _bucket_policy_statements(main_text).get("DenyTranscriptStagingPut", "")
    if "aws_iam_role.github_ci_persona_verdict.arn" not in put or put.count("aws_iam_role.") != 1:
        problems.append("DenyTranscriptStagingPut must except exactly the persona-verdict role")
    return problems


def writer_read_problems(writer_text: str, main_text: str) -> list[str]:
    blocks = [b for b in _jsonencode_statement_blocks(_strip_comments(writer_text)) if "transcript_staging" in b]
    problems = [] if len(blocks) == 1 else [f"expected one writer staging statement, found {len(blocks)}"]
    for block in blocks[:1]:
        if _field(block, "Sid") != '"TranscriptStagingRead"':
            problems.append("writer staging statement is not TranscriptStagingRead")
        if _field(block, "Effect") != '"Allow"':
            problems.append("TranscriptStagingRead is not an Allow")
        if _field(block, "Action") != '["s3:GetObject"]':
            problems.append(f"TranscriptStagingRead actions are {_field(block, 'Action')}")
        if _field(block, "Resource") != f"[{_ROOT_RESOURCE}]":
            problems.append(f"TranscriptStagingRead resources are {_field(block, 'Resource')}")
        if "Condition" in block:
            problems.append("TranscriptStagingRead carries a Condition")
    read = _bucket_policy_statements(main_text).get("DenyTranscriptStagingRead", "")
    if "aws_iam_role.ducklake_telemetry_writer.arn" not in read or read.count("aws_iam_role.") != 1:
        problems.append("DenyTranscriptStagingRead must except exactly the telemetry writer role")
    return problems


def naming_problems(files: dict[str, str]) -> list[str]:
    problems: list[str] = []
    for name, raw in files.items():
        text = _strip_comments(raw)
        if re.search(r"transcript-staging(?!-expiry\")", text) and name != "ducklake_lambdas.tf":
            problems.append(f"{name} names the staging prefix literally")
        refs = any(local in text for local in _PREFIX_LOCALS)
        if refs and name not in {
            "ducklake_lambdas.tf",
            "main.tf",
            "oidc_persona_verdict_role.tf",
            "ducklake_telemetry_writer.tf",
        }:
            problems.append(f"{name} names a staging prefix local")
    main = _strip_comments(files.get("main.tf", ""))
    carriers = [sid for sid, block in _bucket_policy_statements(main).items() if "transcript_staging" in block]
    if carriers != list(_DENIES):
        problems.append(f"bucket policy statements naming the prefix are {carriers}")
    lifecycle = _resource_body(main, "aws_s3_bucket_lifecycle_configuration", "data_lake") or ""
    ruled = [r for r in re.findall(r'id\s*=\s*"([^"]+)"', lifecycle) if "transcript" in r]
    if ruled != ["transcript-staging-expiry"]:
        problems.append(f"lifecycle staging rules are {ruled}")
    if sum(lifecycle.count(local) for local in _PREFIX_LOCALS) != 1:
        problems.append("lifecycle config must name the staging prefix local exactly once")
    return problems


def depends_problems(persona_text: str, writer_text: str) -> list[str]:
    problems: list[str] = []
    for label, text, rtype, rname in (
        ("persona-verdict", persona_text, "aws_iam_role_policy", "github_ci_persona_verdict"),
        ("writer", writer_text, "aws_iam_role_policy", "ducklake_telemetry_writer"),
    ):
        body = _resource_body(_strip_comments(text), rtype, rname) or ""
        if not re.search(r"depends_on\s*=\s*\[\s*aws_s3_bucket_policy\.data_lake_https_only\s*\]", body):
            problems.append(f"{label} role policy lacks depends_on the bucket policy")
    return problems


def _tf_files() -> dict[str, str]:
    return {p.name: _read(p) for p in sorted(_PERSONAL.glob("*.tf"))}


def test_bucket_policy_keeps_https_deny_and_holds_the_four_staging_denies() -> None:
    assert deny_problems(_read(_MAIN)) == []


def test_staging_put_is_persona_verdict_role_only() -> None:
    assert persona_put_problems(_read(_PERSONA_ROLE), _read(_MAIN)) == []


def test_staging_read_is_writer_only() -> None:
    assert writer_read_problems(_read(_WRITER_ROLE), _read(_MAIN)) == []


def test_staging_overwrite_is_refused() -> None:
    block = _bucket_policy_statements(_read(_MAIN))["DenyTranscriptStagingOverwrite"]
    assert _field(block, "Action") == '"s3:PutObject"'
    assert _condition(block) == ("Null", '"s3:if-none-match"', '"true"')
    assert _field(block, "Resource") == _ROOT_RESOURCE


def test_staging_delete_is_platform_admin_only() -> None:
    block = _bucket_policy_statements(_read(_MAIN))["DenyTranscriptStagingDelete"]
    assert _field(block, "Action") == '"s3:DeleteObject*"'
    assert _condition(block) == ("ArnNotLike", '"aws:PrincipalArn"', '"arn:aws:iam::${var.account_id}:role/PlatformAdmin"')
    assert "role/PlatformAdmin" in block and block.count("arn:aws:iam::") == 1


def test_no_other_grant_names_the_staging_prefix() -> None:
    assert naming_problems(_tf_files()) == []


def test_grants_depend_on_the_bucket_policy() -> None:
    assert depends_problems(_read(_PERSONA_ROLE), _read(_WRITER_ROLE)) == []


def test_locals_declare_the_prefix_once() -> None:
    text = _strip_comments(_read(_LOCALS))
    assert re.findall(r'^\s*transcript_staging_data_prefix\s*=\s*"transcript-staging"\s*$', text, re.M)
    assert re.findall(
        r'^\s*transcript_staging_persona_verdict_prefix\s*=\s*"\$\{local\.transcript_staging_data_prefix\}/persona-verdict"\s*$',
        text,
        re.M,
    )


def test_red_deny_shapes() -> None:
    base = _read(_MAIN)
    for sid in _DENIES:
        start = base.index(f'Sid       = "{sid}"')
        end = base.index("      },", start) if sid != "DenyTranscriptStagingDelete" else base.index("      }\n    ]", start)
        block = base[start:end]
        mutations = {
            "widen to bucket": block.replace(_ROOT_RESOURCE, f'"{_BUCKET_ARN}"'),
            "widen to bucket objects": block.replace(_ROOT_RESOURCE, f'"{_BUCKET_ARN}/*"'),
            "narrow principal": block.replace('Principal = "*"', 'Principal = { AWS = "x" }'),
            "bucket policy action": re.sub(r'(Action\s*=\s*)"[^"]+"', r'\1["s3:PutBucketPolicy", "s3:ListBucket"]', block),
            "allow": block.replace('"Deny"', '"Allow"'),
        }
        for label, mutated in mutations.items():
            assert mutated != block, f"{sid}: {label} did not mutate"
            assert deny_problems(base.replace(block, mutated)), f"{sid}: {label} stayed green"


def test_red_missing_or_extra_deny() -> None:
    base = _read(_MAIN)
    assert deny_problems(base.replace("DenyTranscriptStagingOverwrite", "DenyOther"))
    assert deny_problems(base.replace('Sid       = "DenyNonHTTPS"', 'Sid       = "DenyNonHTTPS2"'))
    assert deny_problems(base.replace('"s3:if-none-match" = "true"', '"s3:if-none-match" = "false"'))


def test_red_exceptions_gain_a_principal() -> None:
    base = _read(_MAIN)
    wider = base.replace(
        '"aws:PrincipalArn" = aws_iam_role.ducklake_telemetry_writer.arn',
        '"aws:PrincipalArn" = [aws_iam_role.ducklake_telemetry_writer.arn, aws_iam_role.github_ci_persona_verdict.arn]',
    )
    assert wider != base
    assert deny_problems(wider)
    assert writer_read_problems(_read(_WRITER_ROLE), wider)
    wider_put = base.replace(
        '"aws:PrincipalArn" = aws_iam_role.github_ci_persona_verdict.arn',
        '"aws:PrincipalArn" = [aws_iam_role.github_ci_persona_verdict.arn, aws_iam_role.ducklake_telemetry_writer.arn]',
    )
    assert wider_put != base
    assert persona_put_problems(_read(_PERSONA_ROLE), wider_put)


def test_red_persona_put_widens() -> None:
    role, main = _read(_PERSONA_ROLE), _read(_MAIN)
    for old, new in (
        ('actions   = ["s3:PutObject"]', 'actions   = ["s3:PutObject", "s3:GetObject"]'),
        ('actions   = ["s3:PutObject"]', 'actions   = ["s3:PutObject", "s3:DeleteObject"]'),
        ("${local.transcript_staging_persona_verdict_prefix}/*", "${local.transcript_staging_data_prefix}/*"),
        ("${local.transcript_staging_persona_verdict_prefix}/*", "*"),
    ):
        assert old in role
        assert persona_put_problems(role.replace(old, new, 1), main), (old, new)
    assert persona_put_problems(role.replace('sid       = "TranscriptStagingPut"', 'sid       = "Other"'), main)


def test_red_writer_read_widens() -> None:
    writer, main = _read(_WRITER_ROLE), _read(_MAIN)
    marker = 'Sid      = "TranscriptStagingRead"'
    head, tail = writer.split(marker)
    for extra in ("s3:PutObject", "s3:ListBucket", "s3:DeleteObject"):
        mutated = head + marker + tail.replace('["s3:GetObject"]', f'["s3:GetObject", "{extra}"]', 1)
        assert mutated != writer
        assert writer_read_problems(mutated, main), extra


def test_red_other_grant_names_the_prefix() -> None:
    files = _tf_files()
    assert naming_problems({**files, "extra.tf": 'resource "x" "y" { r = "${local.transcript_staging_data_prefix}/*" }'})
    assert naming_problems({**files, "extra.tf": 'r = "transcript-staging/other/*"'})
    assert naming_problems(
        {**files, "ducklake_maintenance.tf": files["ducklake_maintenance.tf"] + 'x = "transcript-staging/"'}
    )


def test_red_grant_loses_depends_on() -> None:
    persona, writer = _read(_PERSONA_ROLE), _read(_WRITER_ROLE)
    dep = "depends_on = [aws_s3_bucket_policy.data_lake_https_only]"
    assert depends_problems(persona.replace(dep, ""), writer)
    assert depends_problems(persona, writer.replace(dep, ""))
