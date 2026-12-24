"""Mirror test of scripts/checks/iam_tf/validate_ci_branch_state_fence.py (rec-4632)."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from scripts.checks import registry
from scripts.checks.iam_tf import _manifest
from scripts.checks.iam_tf import validate_ci_branch_state_fence as mod
from scripts.ci_rca import evidence

_ROOT = Path(__file__).resolve().parents[3]
_B = "${aws_s3_bucket.data_lake.arn}"


def _hcl(
    actions=mod.FENCE_ACTIONS,
    prefixes=mod.FENCE_PREFIXES,
    effect="Deny",
    condition="",
    present=True,
    source="",
    extra="",
    comment="",
) -> str:
    acts = ", ".join(f'"{a}"' for a in sorted(actions))
    res = ", ".join(f'"{_B}/{p}"' for p in prefixes)
    stmt = (
        f'statement {{\n sid = "{mod.FENCE_SID}"\n effect = "{effect}"\n actions = [{acts}]\n'
        f" resources = [{res}{comment}]\n{extra}{condition}\n}}"
        if present
        else ""
    )
    return (
        'data "aws_iam_policy_document" "github_ci_branch" {\n'
        f"{source}\n"
        'statement {\n sid = "S3ReadWrite"\n effect = "Allow"\n actions = ["s3:GetObject"]\n'
        f' resources = ["{_B}/*"]\n}}\n{stmt}\n}}\n'
        'resource "aws_iam_role_policy" "github_ci_branch" {\n'
        ' name = "x"\n role = aws_iam_role.github_ci_branch.id\n'
        " policy = data.aws_iam_policy_document.github_ci_branch.json\n}\n"
    )


def test_synthetic_baseline_is_green() -> None:
    assert mod.fence_problems(_hcl()) == []


def test_live_tree_passes() -> None:
    text = mod._vir._read_root_text(_ROOT / "terraform" / "personal")
    assert mod.fence_problems(text) == []


@pytest.mark.parametrize("verb", sorted(mod.FENCE_ACTIONS))
def test_red_on_each_dropped_verb(verb: str) -> None:
    assert mod.fence_problems(_hcl(actions=mod.FENCE_ACTIONS - {verb}))


@pytest.mark.parametrize("prefix", mod.FENCE_PREFIXES)
def test_red_on_each_dropped_prefix(prefix: str) -> None:
    assert mod.fence_problems(_hcl(prefixes=tuple(p for p in mod.FENCE_PREFIXES if p != prefix)))


def test_red_on_allow_effect() -> None:
    assert mod.fence_problems(_hcl(effect="Allow"))


def test_red_on_added_condition() -> None:
    cond = ' condition {\n test = "StringEquals"\n variable = "aws:PrincipalTag/x"\n values = ["y"]\n }'
    assert mod.fence_problems(_hcl(condition=cond))


def test_red_when_statement_absent() -> None:
    assert mod.fence_problems(_hcl(present=False))


def test_red_on_unresolvable_source_document() -> None:
    problems = mod.fence_problems(_hcl(source="source_policy_documents = [data.aws_iam_policy_document.missing.json]"))
    assert any("unresolvable" in p for p in problems)


def test_s3_wildcard_action_satisfies() -> None:
    assert mod.fence_problems(_hcl(actions={"s3:*"})) == []


def test_registered_pre_and_full() -> None:
    name = "validate_ci_branch_state_fence"
    assert name in {s.name for s in registry.pre_sequence() if s.kind == "check"}
    assert next(e for e in _manifest.ENTRIES if e.name == name).full_segment == "full_after_lint"


def test_red_when_prefix_only_in_comment() -> None:
    narrowed = tuple(p for p in mod.FENCE_PREFIXES if p != "tfplan/*")
    assert mod.fence_problems(_hcl(prefixes=narrowed, comment=f'\n # "{_B}/tfplan/*"\n'))


@pytest.mark.parametrize("extra", ['not_resources = ["x"]', 'not_actions = ["s3:Get*"]', 'dynamic "condition" {}'])
def test_red_on_unparseable_constructs(extra: str) -> None:
    assert any("cannot parse" in p for p in mod.fence_problems(_hcl(extra=extra + "\n")))


def test_red_on_override_policy_documents() -> None:
    assert mod.fence_problems(_hcl(source="override_policy_documents = [data.aws_iam_policy_document.x.json]"))


def test_red_when_fence_only_in_another_role_document() -> None:
    other = _hcl().replace("github_ci_branch", "other_role")
    plain = _hcl(present=False)
    assert mod.fence_problems(plain + other)


def _tree(tmp_path: Path, text: str | None) -> Path:
    d = tmp_path / "terraform" / "personal"
    d.mkdir(parents=True)
    if text is not None:
        (d / "a.tf").write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(("text", "red"), [(_hcl(), False), (_hcl(present=False), True), (None, True)])
def test_entry_point(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str | None, red: bool) -> None:
    monkeypatch.setattr(mod._common, "ROOT", _tree(tmp_path, text))
    failed: list[str] = []
    mod.validate_ci_branch_state_fence(failed)
    assert bool(failed) is red


def test_red_when_role_policy_mapping_absent() -> None:
    problems = mod.fence_problems(_hcl().split("resource ")[0])
    assert any("cannot resolve" in p for p in problems)


_WRITE = [f"{_B}/{p}" for p in mod.WRITE_PATTERNS]
_PACKAGE_KEYS = (
    "lambda-packages/ducklake-writer.zip",
    "lambda-packages/0123abc/ducklake-writer.zip",
    "ducklake-extensions/v1.0.0/ducklake.duckdb_extension",
    "ducklake-pgclient/pg_dump16",
    "deploy-records/ducklake/agent-platform-ducklake-writer.json",
)


def _live_text() -> str:
    return mod._vir._read_root_text(_ROOT / "terraform" / "personal")


def _allow(actions: str = '["s3:PutObject"]', resources: list[str] | None = None, extra: str = "") -> str:
    """The baseline role document plus one more Allow statement."""
    res = ", ".join(f'"{r}"' for r in (_WRITE if resources is None else resources))
    stmt = f'statement {{\n sid = "Extra"\n effect = "Allow"\n actions = {actions}\n resources = [{res}{extra}]\n}}'
    return _hcl(source=stmt)


def _live_write_patterns() -> list[str]:
    text = mod._COMMENT_LINE_RE.sub("", _live_text())
    docs = mod._cwi._parse_full_policy_documents(text)
    allows = [s for s in mod._vir._resolve_statements("github_ci_branch", docs) if s["effect"] == "Allow"]
    puts = [s["resources_raw"] for s in allows if any(fnmatchcase("s3:PutObject", a) for a in s["actions"])]
    return [r.removeprefix(f"{_B}/") for raw in puts for r in mod._vir._QUOTED_RE.findall(raw)]


def test_branch_role_cannot_write_package_prefixes() -> None:
    assert mod.write_problems(_live_text()) == []
    patterns = _live_write_patterns()
    assert patterns
    assert [k for k in _PACKAGE_KEYS if any(fnmatchcase(k, p) for p in patterns)] == []


def test_branch_role_may_write_the_objects_its_jobs_write() -> None:
    workflow = (_ROOT / ".github" / "workflows" / "cost-reconciliation.yml").read_text(encoding="utf-8")
    report = re.search(r"s3://agent-platform-data-lake/(cost-reconciliation-reports/\S+?)\"", workflow)
    assert report
    keys = [report.group(1).replace("${MONTH}", "2026-12"), f"{evidence._EVIDENCE_PREFIX}/{'0' * 64}.json"]
    patterns = _live_write_patterns()
    assert [k for k in keys if not any(fnmatchcase(k, p) for p in patterns)] == []


def test_the_write_list_itself_is_green() -> None:
    assert mod.write_problems(_hcl()) == []
    assert mod.write_problems(_allow()) == []


@pytest.mark.parametrize("prefix", ["*", "lambda-packages/*", "tf-provider-mirror/*", "ci-rca-evidence/*"])
def test_red_on_a_write_outside_the_list(prefix: str) -> None:
    assert mod.write_problems(_allow(resources=[*_WRITE, f"{_B}/{prefix}"]))


@pytest.mark.parametrize(
    "action", ["s3:DeleteObject", "s3:DeleteObjectVersion", "s3:Put*", "s3:*", "*", "S3:PutObject", "s3:PutObjectAcl"]
)
def test_red_on_any_other_write_action(action: str) -> None:
    assert mod.write_problems(_allow(actions=f'["{action}"]'))


def test_red_on_a_literal_arn_resource() -> None:
    assert mod.write_problems(_allow(resources=[f"arn:aws:s3:::agent-platform-data-lake/{mod.WRITE_PATTERNS[0]}"]))


def test_red_on_a_computed_resource_beside_the_list() -> None:
    assert mod.write_problems(_allow(extra=", local.more"))


@pytest.mark.parametrize("actions", ['concat(["s3:GetObject"], local.more)', '["s3:GetObject", local.more]', "local.more"])
def test_red_on_a_computed_actions_list(actions: str) -> None:
    assert any("cannot parse" in p for p in mod.write_problems(_allow(actions=actions)))


@pytest.mark.parametrize("kind", ["aws_iam_role_policy", "aws_iam_role_policy_attachment"])
def test_red_on_a_second_policy_on_the_role(kind: str) -> None:
    second = f'resource "{kind}" "more" {{\n role = aws_iam_role.github_ci_branch.name\n}}\n'
    assert any("policy resources" in p for p in mod.write_problems(_hcl() + second))


@pytest.mark.parametrize(
    "attribute", ["inline_policy {\n }", 'managed_policy_arns = ["arn:aws:iam::aws:policy/AmazonS3FullAccess"]']
)
def test_red_on_a_grant_inside_the_role_block(attribute: str) -> None:
    role = f'resource "aws_iam_role" "github_ci_branch" {{\n {attribute}\n}}\n'
    assert any("grant the check cannot see" in p for p in mod.write_problems(_hcl() + role))


@pytest.mark.parametrize(
    "attribute", ["role = local.x", 'role = "${local.x}"', "roles = [aws_iam_role.github_ci_pr.name, local.x]", "role = var.r"]
)
def test_red_on_a_policy_resource_naming_its_role_indirectly(attribute: str) -> None:
    second = f'resource "aws_iam_role_policy_attachment" "more" {{\n {attribute}\n}}\n'
    assert any("indirectly" in p for p in mod.write_problems(_hcl() + second))


@pytest.mark.parametrize(
    "source",
    [
        "source_policy_documents = [data.aws_iam_policy_document.ci_ssm_refresh_read.json, local.extra]",
        "source_policy_documents = concat([data.aws_iam_policy_document.ci_ssm_refresh_read.json], local.more)",
        "source_json = local.extra",
        "override_json = local.extra",
    ],
)
def test_red_on_a_source_the_check_cannot_read(source: str) -> None:
    shared = 'data "aws_iam_policy_document" "ci_ssm_refresh_read" {\n}\n'
    assert any("cannot parse" in p for p in mod.write_problems(_hcl(source=source) + shared))


def test_write_list_fails_loud_when_the_document_is_unreadable() -> None:
    missing = "source_policy_documents = [data.aws_iam_policy_document.missing.json]"
    assert any("unresolvable" in p for p in mod.write_problems(_hcl(source=missing)))
    assert any("cannot resolve" in p for p in mod.write_problems(_hcl().split("resource ")[0]))


_DENY = '{\n Sid = "D"\n Effect = "Deny"\n Principal = "*"\n Action = "s3:*"\n Resource = "*"\n }'


def _s3_policy(
    statements: str = f"[{_DENY}]", value: str = "", kind: str = "aws_s3_bucket_policy", key: str = "policy"
) -> str:
    value = value or f'jsonencode({{\n Version = "2012-10-17"\n Statement = {statements}\n }})'
    return f'resource "{kind}" "p" {{\n bucket = aws_s3_bucket.data_lake.id\n {key} = {value}\n}}\n'


def test_an_s3_policy_of_literal_deny_statements_is_green() -> None:
    assert mod.write_problems(_hcl() + _s3_policy()) == []
    assert mod.write_problems(_hcl() + _s3_policy(f"[\n{_DENY},\n{_DENY},\n]")) == []


def _with_key(key: str) -> str:
    return _s3_policy(f"[{_DENY.replace('Resource = ', f'{key} = local.v{chr(10)} Resource = ')}]")


@pytest.mark.parametrize(
    "policy",
    [
        _s3_policy(f"[{_DENY.replace('Deny', 'Allow')}]"),
        _s3_policy(f"[{_DENY}, {_DENY.replace('Deny', 'Allow')}]"),
        _s3_policy(f"[{_DENY.replace('Effect', chr(34) + 'Effect' + chr(34))}]"),
        _s3_policy(f"[{_DENY.replace(chr(34) + 'Deny' + chr(34), 'local.effect')}]"),
        _s3_policy(f"[{_DENY.replace('Effect = ', 'Effect = local.x\n Effect = ')}]"),
        _s3_policy(f"[{_DENY}, local.more]"),
        _s3_policy(f"concat([{_DENY}], local.more)"),
        _s3_policy("local.statements"),
        _s3_policy("[]"),
        _s3_policy(f"[{_DENY}]\n Statement = local.more"),
        _s3_policy(f"[{_DENY}]\n {chr(34)}Statement{chr(34)} = local.more"),
        _s3_policy(value="local.policy"),
        _s3_policy(value="<<EOF\n{}\nEOF"),
        _s3_policy(value='"{}"'),
        _s3_policy(value='jsonencode({\n Version = "2012-10-17"\n })'),
        _s3_policy(value="data.aws_iam_policy_document.github_ci_branch.json"),
        _s3_policy(value=f"jsonencode({{\n Statement = [{_DENY}]\n }}) == local.x ? local.y : local.z"),
        _s3_policy(f"[{_DENY.replace('Effect = ', '(local.k) = local.v' + chr(10) + ' Effect = ')}]"),
        _s3_policy(
            f"[{_DENY.replace('Effect = ', chr(34) + '${local.k}' + chr(34) + ' : local.v' + chr(10) + ' Effect = ')}]"
        ),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", 'trimsuffix(local.b, "}")'),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", "local.b # }"),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", "<<EOF\n}\nEOF"),
        'resource "aws_s3_bucket_policy" "p" { policy = local.policy }\n',
        _with_key('"Eff%{if true}ect%{endif}"'),
        _with_key("local.keys[local.i]"),
        _with_key("true ? local.k : local.j"),
        _s3_policy("[{for k, v in local.m : k => v}]"),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", 'lookup("https://x", {\n })'),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", '"${\n local.b\n }"'),
        _s3_policy(value="local.policy").replace("aws_s3_bucket.data_lake.id", '"${replace(local.b, "}", "")}"'),
        _s3_policy(f"""[{_DENY.replace('Resource = "*"', 'Resource = "${join("#", [])}" }, { Effect = "Allow"')}]"""),
        _s3_policy("local.statements", kind="aws_s3_bucket"),
        _s3_policy("local.statements", kind="aws_s3control_access_point_policy"),
        _s3_policy("local.statements", kind="aws_s3tables_table_bucket_policy", key="resource_policy"),
    ],
)
def test_ci_branch_check_follow_on_a(policy: str) -> None:
    assert any("literal Deny statements" in p for p in mod.write_problems(_hcl() + policy))


@pytest.mark.parametrize(
    "line",
    [
        'resource "aws_iam_role_policy" "more-writes" {',
        "resource aws_iam_role_policy more {",
        'resource\n "aws_iam_role_policy" "more" {',
        'resource "aws_iam_role_policy_attachment" /* x */ "more" {',
        'data "aws_iam_policy_document" "more-writes" {',
        'resource "aws_s3_bucket_policy" "more-writes" {',
    ],
)
def test_ci_branch_check_follow_on_d(line: str) -> None:
    more = f"{line}\n role = aws_iam_role.github_ci_branch.name\n}}\n"
    assert any("cannot read it" in p for p in mod.write_problems(_hcl() + more))


def test_comments_and_brackets_in_strings_leave_a_deny_policy_green() -> None:
    policy = _s3_policy(f"[{_DENY.replace(chr(34) + 'Deny' + chr(34), chr(34) + 'Deny' + chr(34) + ' # why }')}]")
    assert mod.write_problems(_hcl() + policy.replace('Sid = "D"', 'Sid = "a/*{"')) == []


def test_a_deny_policy_with_a_url_in_a_one_line_condition_is_green() -> None:
    condition = 'Condition = { StringLike = { "aws:x" = "https://a//#" } }\n Resource = '
    assert mod.write_problems(_hcl() + _s3_policy(f"[{_DENY.replace('Resource = ', condition)}]")) == []


@pytest.mark.parametrize("tail", ['x = "open\n', 'x = "${a # b}"\n', 'x = "${a"\n', "x = <<EOF\nno end\n", "/* open\n"])
def test_text_the_reader_cannot_finish_is_a_finding(tail: str) -> None:
    assert any("cannot read it" in p for p in mod.write_problems(_hcl() + f"locals {{\n {tail}}}\n"))


def test_a_block_comment_is_a_finding() -> None:
    more = '/* c */ resource "aws_iam_role_policy" "more-writes" {\n role = aws_iam_role.github_ci_branch.name\n}\n'
    assert any("cannot read it" in p for p in mod.write_problems(_hcl() + more))
    hidden = _s3_policy("local.statements").replace("policy = ", "/* c */ policy = ")
    assert any("cannot read it" in p for p in mod.write_problems(_hcl() + hidden))


@pytest.mark.parametrize("line", ["data = local.x", "  data.aws_iam_policy_document.x.json,", "resource = local.y"])
def test_a_line_that_opens_no_block_is_green(line: str) -> None:
    assert mod.write_problems(f"locals {{\n{line}\n}}\n" + _hcl()) == []


def test_entry_point_reports_a_write_outside_the_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(mod._common, "ROOT", _tree(tmp_path, _allow(resources=[f"{_B}/*"])))
    failed: list[str] = []
    mod.validate_ci_branch_state_fence(failed)
    assert len(failed) == 1 and "s3:PutObject" in failed[0]


def test_a_string_left_open_at_the_end_of_the_text_cannot_be_read() -> None:
    assert mod._tokens('x = "open') is None


def test_a_heredoc_ends_only_on_its_tag_alone() -> None:
    hidden = "locals {\nx = <<EOF\nEOF x\n<<Z\nEOF\n}\n" + _s3_policy(value="local.open") + "locals {\ny = <<Z\nZ\n}\n"
    assert any("literal Deny statements" in p for p in mod.write_problems(_hcl() + hidden))
    assert mod.write_problems(_hcl() + "locals {\nx = <<-EOF\n  EOF x\n  EOF \n}\n") == []
