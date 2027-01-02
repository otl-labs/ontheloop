"""validate_persona_verdict_egress: the live tree is green, one red fixture per refused shape, registered in both tiers."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.checks import _common, registry
from scripts.checks.misc import validate_persona_verdict_egress as v
from tests.fixtures import provider_choices

LIVE = Path(_common.ROOT)
KEYED = ".github/workflows/persona-verdict-keyed.yml"
SHA = "a0aec960f8e7f7f2a0335a089fb53d28a4bedeab"  # pragma: allowlist secret
CHECKOUT = "actions/checkout@" + "a" * 40
SELF_CHECK = v.RUN_PREFIX + "egress-self-check"
Docs = dict[str, Any]
STS_T = "sts.{aws_region}.amazonaws.com:443"
SSM_T = "ssm.{aws_region}.amazonaws.com:443"
DEEPSEEK, ANTHROPIC = "api.deepseek.com:443", "api.anthropic.com:443"
SMOKE_RUN = v.RUN_PREFIX + "inference-smoke"
VERDICT_JOB = "egress-fail-closed-verdict"


def _filter_step() -> dict[str, Any]:
    return {
        "uses": f"step-security/harden-runner@{SHA}",
        "with": {
            "egress-policy": "block",
            "allowed-endpoints": "sts.amazonaws.com:443",
            "disable-telemetry": True,
            "disable-sudo-and-containers": False,
        },
    }


def _keyed_job(**extra: Any) -> dict[str, Any]:
    job: dict[str, Any] = {
        "runs-on": "ubuntu-latest",
        "permissions": {"id-token": "write", "contents": "read"},
        "steps": [
            _filter_step(),
            {"uses": CHECKOUT, "with": {"path": "main", "persist-credentials": False}},
            {"run": "sudo " + v.RUN_PREFIX + "egress-floor"},
            {"run": v.MKDIR},
            {"run": SELF_CHECK},
            {"run": "echo later"},
            {"run": SELF_CHECK, "if": "always()"},
        ],
    }
    job.update(extra)
    return job


def _good() -> Docs:
    cfg = yaml.safe_load((LIVE / v.list_rel()).read_text(encoding="utf-8"))
    cfg["jobs"][KEYED] = {"smoke": ["sts.amazonaws.com:443"]}
    probe = yaml.safe_load((LIVE / v.PROBE).read_text(encoding="utf-8"))
    keyed = {
        "name": "persona-verdict-keyed",
        "on": {"workflow_dispatch": {}},
        "permissions": {},
        "jobs": {"smoke": _keyed_job()},
    }
    return {"cfg": cfg, "probe": probe, "keyed": keyed, "version": cfg["filter"]["version"]}


def _tree(tmp_path: Path, edit: Callable[[Docs], None] | None = None) -> Path:
    docs = copy.deepcopy(_good())
    if edit:
        edit(docs)
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    versions = ("requirements.txt", "requirements-dev.txt")
    copied = (".github/workflows/persona-verdict.yml", "scripts/personas/keyed_sequence.py", *versions)
    for rel in (*provider_choices.FILES, *copied):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text((LIVE / rel).read_text(encoding="utf-8"), encoding="utf-8")
    reg = tmp_path / "terraform/personal/account_names.tf"
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text((LIVE / "terraform/personal/account_names.tf").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / v.list_rel()).write_text(yaml.safe_dump(docs["cfg"]), encoding="utf-8")
    wf = tmp_path / ".github/workflows"
    wf.mkdir(parents=True, exist_ok=True)
    (wf / "persona-verdict-egress-probe.yml").write_text(_render(docs["probe"], docs["version"]), encoding="utf-8")
    if docs["keyed"] is not None:
        (wf / "persona-verdict-keyed.yml").write_text(_render(docs["keyed"], docs["version"]), encoding="utf-8")
    return tmp_path


def _render(doc: dict[str, Any], version: str) -> str:
    lines = []
    for line in yaml.safe_dump(doc).splitlines():
        lines.append(f"{line}  # {version}" if "uses: step-security/harden-runner@" in line and version else line)
    return "\n".join(lines) + "\n"


def _problems(tmp_path: Path, edit: Callable[[Docs], None] | None) -> list[str]:
    return v.check_tree(_tree(tmp_path, edit))[0]


def _job(d: Docs) -> dict[str, Any]:
    return d["keyed"]["jobs"]["smoke"]


def _step0(d: Docs) -> dict[str, Any]:
    return _job(d)["steps"][0]


def _red(name: str, message: str, edit: Callable[[Docs], None]) -> Any:
    return pytest.param(edit, message, id=name)


def _set_with(key: str, value: Any) -> Callable[[Docs], None]:
    return lambda d: _step0(d)["with"].update({key: value})


def _set_endpoints(hosts: str, row: list[str] | None = None) -> Callable[[Docs], None]:
    def edit(d: Docs) -> None:
        _step0(d)["with"]["allowed-endpoints"] = hosts
        if row is not None:
            d["cfg"]["jobs"][KEYED]["smoke"] = row

    return edit


def _insert(index: int, step: dict[str, Any]) -> Callable[[Docs], None]:
    return lambda d: _job(d)["steps"].insert(index, step)


def _checkout_with(**extra: Any) -> Callable[[Docs], None]:
    return lambda d: _job(d)["steps"][1]["with"].update(extra)


def _unrowed(job: dict[str, Any], workflow: dict[str, Any] | None = None) -> Callable[[Docs], None]:
    def edit(d: Docs) -> None:
        d["keyed"]["jobs"]["other"] = job
        if workflow:
            d["keyed"].update(workflow)

    return edit


def _plain_job(**extra: Any) -> dict[str, Any]:
    job: dict[str, Any] = {"runs-on": "ubuntu-latest", "steps": [{"run": "echo hi"}]}
    job.update(extra)
    return job


def _drop_self_check(d: Docs) -> None:
    del _job(d)["steps"][4]


def _prefixless(d: Docs) -> None:
    _job(d)["steps"][4] = {"run": v.PROBE_PREFIX + "egress-self-check"}


def _templated(row: list[str] | None = None, filt: str | None = None, smoke: bool = False) -> Callable[[Docs], None]:
    """Give the keyed job a keyprep sibling whose aws_region output comes from the action, and a templated filter."""

    def edit(d: Docs) -> None:
        d["keyed"]["jobs"]["keyprep"] = {
            "runs-on": "ubuntu-latest",
            "outputs": {"aws_region": "${{ steps.region.outputs.aws_region }}"},
            "steps": [{"id": "region", "uses": "./.github/actions/aws-region"}],
        }
        _job(d)["needs"] = ["keyprep"]
        want = row or [STS_T]
        _step0(d)["with"]["allowed-endpoints"] = filt if filt is not None else " ".join(_expr(h) for h in want)
        d["cfg"]["jobs"][KEYED]["smoke"] = want
        if smoke:
            _job(d)["steps"].insert(5, {"id": "s", "run": SMOKE_RUN})

    return edit


def _expr(host: str) -> str:
    return host.replace("{aws_region}", "${{ needs.keyprep.outputs.aws_region }}")


def _smoke_filter(joiner: str, trail: str = "") -> Callable[[Docs], None]:
    want = [STS_T, SSM_T, DEEPSEEK, ANTHROPIC]
    return _templated(want, joiner.join(_expr(h) for h in want) + trail, smoke=True)


def _stale_row(d: Docs) -> None:
    d["cfg"]["jobs"][KEYED]["gone"] = ["sts.amazonaws.com:443"]


def _no_row(d: Docs) -> None:
    del d["cfg"]["jobs"][KEYED]


def _wildcard(d: Docs) -> None:
    d["cfg"]["wildcard_residuals"] = ["*.example.com:443"]
    _set_endpoints("*.example.com:443", ["*.example.com:443"])(d)


def _probe_job(d: Docs, name: str = "egress-probe") -> dict[str, Any]:
    return d["probe"]["jobs"][name]


RED = [
    _red("step0-missing", "step 0 must use exactly", lambda d: _job(d)["steps"].pop(0)),
    _red("self-check-shell", "must be the self-check", lambda d: _job(d)["steps"][4].update({"shell": "true {0}"})),
    _red("self-check-env", "must be the self-check", lambda d: _job(d)["steps"][4].update({"env": {"X": "1"}})),
    _red("job-defaults", "sets defaults:", lambda d: _job(d).update({"defaults": {"run": {"shell": "true {0}"}}})),
    _red("workflow-defaults", "sets defaults:", lambda d: d["keyed"].update({"defaults": {"run": {"shell": "true {0}"}}})),
    _red("no-steps", "no steps", lambda d: _job(d).update({"steps": []})),
    _red("filter-second", "step 0 must use exactly", _insert(0, {"uses": CHECKOUT})),
    _red(
        "wrong-sha", "step 0 must use exactly", lambda d: _step0(d).update({"uses": "step-security/harden-runner@" + "b" * 40})
    ),
    _red("wrong-version-comment", "version comment", lambda d: d.update({"version": "v1.0.0"})),
    _red("no-version-comment", "version comment", lambda d: d.update({"version": ""})),
    _red("audit-mode", "egress-policy must be block", _set_with("egress-policy", "audit")),
    _red("telemetry-on", "disable-telemetry must be true", _set_with("disable-telemetry", False)),
    _red(
        "sudo-and-containers-on", "disable-sudo-and-containers must be false", _set_with("disable-sudo-and-containers", True)
    ),
    _red("extra-host", "differ from the job's row", _set_endpoints("sts.amazonaws.com:443 example.com:443")),
    _red("missing-host", "differ from the job's row", _set_endpoints("", ["sts.amazonaws.com:443"])),
    _red("expression-in-with", "holds an expression", _set_with("allowed-endpoints", "${{ vars.X }}")),
    _red("policy-store-input", "with: keys must be exactly", _set_with("policy", "x")),
    _red("if-on-step0", "if: or continue-on-error", lambda d: _step0(d).update({"if": "always()"})),
    _red("continue-on-error-on-step0", "if: or continue-on-error", lambda d: _step0(d).update({"continue-on-error": True})),
    _red("if-on-self-check", "must be the self-check", lambda d: _job(d)["steps"][4].update({"if": "always()"})),
    _red(
        "continue-on-error-on-self-check",
        "must be the self-check",
        lambda d: _job(d)["steps"][4].update({"continue-on-error": True}),
    ),
    _red("drill-job-key", "keys beyond", lambda d: _probe_job(d, "egress-fail-closed").update({"environment": "e"})),
    _red("drill-timeout", "timeout-minutes 10", lambda d: _probe_job(d, "egress-fail-closed").update({"timeout-minutes": 5})),
    _red(
        "drill-no-continue",
        "continue-on-error must be true",
        lambda d: _probe_job(d, "egress-fail-closed").pop("continue-on-error"),
    ),
    _red("probe-continue", "continue-on-error must be true", lambda d: _probe_job(d).update({"continue-on-error": True})),
    _red(
        "verdict-needs", "must need both drill jobs", lambda d: _probe_job(d, VERDICT_JOB).update({"needs": ["egress-probe"]})
    ),
    _red(
        "verdict-permissions",
        "timeout-minutes 30",
        lambda d: _probe_job(d, VERDICT_JOB).update({"permissions": {"contents": "read"}}),
    ),
    _red(
        "verdict-env",
        "env must be exactly",
        lambda d: _probe_job(d, VERDICT_JOB)["steps"][-1].update({"env": {"GH_TOKEN": "x"}}),
    ),
    _red(
        "drill-step-name",
        "names must equal their ids",
        lambda d: _probe_job(d, "egress-fail-closed")["steps"][2].update({"name": "x"}),
    ),
    _red("self-check-absent", "no self-check step", lambda d: _job(d).update({"steps": _job(d)["steps"][:4]})),
    _red("self-check-after-another-step", "must be the self-check", _insert(3, {"run": "echo early"})),
    _red("self-check-missing-between", "must be the self-check", _drop_self_check),
    _red("container", "job-level uses:, container: or services:", lambda d: _job(d).update({"container": "x"})),
    _red("services", "job-level uses:, container: or services:", lambda d: _job(d).update({"services": {"a": {}}})),
    _red("job-level-uses", "job-level uses:, container: or services:", lambda d: _job(d).update({"uses": "./x.yml"})),
    _red("docker-command", "docker command", _insert(5, {"run": "docker run x"})),
    _red("runner-not-latest", "runs-on must be exactly", lambda d: _job(d).update({"runs-on": "ubuntu-22.04"})),
    _red("wildcard", "wildcard endpoint", _wildcard),
    _red("wildcard-residual-without-artifact", "moves no artifact", _wildcard),
    _red("ip-literal", "IP literal", _set_endpoints("1.2.3.4:443", ["1.2.3.4:443"])),
    _red("execute-api", "execute-api", _set_endpoints("a.execute-api.x.com:443", ["a.execute-api.x.com:443"])),
    _red("lambda-url", "lambda-url", _set_endpoints("a.lambda-url.x.com:443", ["a.lambda-url.x.com:443"])),
    _red("endpoint-without-port", "host:port", _set_endpoints("example.com", ["example.com"])),
    _red("stale-row", "names no existing covered job", _stale_row),
    _red("covered-job-no-row", "has no row", _no_row),
    _red("id-token-job-uncovered", "has no row", _unrowed(_plain_job(permissions={"id-token": "write"}))),
    _red("secret-job-uncovered", "has no row", _unrowed(_plain_job(env={"X": "${{ secrets.FOO }}"}))),
    _red("workflow-id-token", "has no row", _unrowed(_plain_job(), {"permissions": {"id-token": "write"}})),
    _red("job-write-all", "has no row", _unrowed(_plain_job(permissions="write-all"))),
    _red("workflow-write-all", "has no row", _unrowed(_plain_job(), {"permissions": "write-all"})),
    _red("workflow-env-secret", "has no row", _unrowed(_plain_job(), {"env": {"X": "${{ secrets.FOO }}"}})),
    _red(
        "workflow-defaults-secret", "has no row", _unrowed(_plain_job(), {"defaults": {"run": {"shell": "${{ secrets.S }}"}}})
    ),
    _red("to-json-secrets", "has no row", _unrowed(_plain_job(env={"X": "${{ toJSON(secrets) }}"}))),
    _red("bracket-secret", "has no row", _unrowed(_plain_job(env={"X": "${{ secrets['FOO'] }}"}))),
    _red("inherit", "has no row", _unrowed(_plain_job(secrets="inherit"))),  # pragma: allowlist secret
    _red("agent-sha-malformed", "agent_sha256", lambda d: d["cfg"]["filter"].update({"agent_sha256": "abc"})),
    _red("agent-sha-missing", "filter needs", lambda d: d["cfg"]["filter"].pop("agent_sha256")),
    _red("filter-sha-malformed", "filter.sha", lambda d: d["cfg"]["filter"].update({"sha": "abc"})),
    _red("filter-supplied-empty", "filter_supplied is empty", lambda d: d["cfg"].update({"filter_supplied": []})),
    _red("residuals-not-a-list", "wildcard_residuals", lambda d: d["cfg"].update({"wildcard_residuals": None})),
    _red("jobs-not-a-mapping", "jobs must be a mapping", lambda d: d["cfg"].update({"jobs": []})),
    _red(
        "secret-in-job-env", "env: holds a secrets expression", lambda d: _job(d).update({"env": {"X": "${{ secrets.FOO }}"}})
    ),
    _red(
        "secret-in-workflow-env",
        "env: holds a secrets expression",
        lambda d: d["keyed"].update({"env": {"X": "${{ secrets.FOO }}"}}),
    ),
    _red(
        "secret-in-pre-step-env",
        "references a secret",
        lambda d: _job(d)["steps"][3].update({"env": {"X": "${{ secrets.FOO }}"}}),
    ),
    _red("secret-in-pre-step-with", "references a secret", _checkout_with(**{"fetch-depth": "${{ secrets.FOO }}"})),
    _red("checkout-token", "with: inputs", _checkout_with(token="x")),
    _red("checkout-ssh-key", "with: inputs", _checkout_with(**{"ssh-key": "x"})),
    _red("checkout-repository", "with: inputs", _checkout_with(repository="o/r")),
    _red("checkout-other-ref", "with: inputs", _checkout_with(ref="main")),
    _red("checkout-persists-credentials", "persist-credentials false", _checkout_with(**{"persist-credentials": True})),
    _red("checkout-unpinned", "not SHA-pinned", lambda d: _job(d)["steps"][1].update({"uses": "actions/checkout@v4"})),
    _red("checkout-without-path-main", "path main", lambda d: _job(d)["steps"][1]["with"].pop("path")),
    _red("unprefixed-self-check", "must be the self-check", _prefixless),
    _red("prefixed-self-check-without-main-checkout", "must be the self-check", lambda d: _job(d)["steps"].pop(1)),
    _red("step-not-a-mapping", "not a mapping", _insert(2, "echo")),
    _red("probe-name", "name must be", lambda d: d["probe"].update({"name": "x"})),
    _red("probe-trigger", "trigger or its paths", lambda d: d["probe"][True]["pull_request"].update({"types": ["opened"]})),
    _red("probe-permissions", "top-level permissions", lambda d: d["probe"].update({"permissions": {"contents": "read"}})),
    _red("probe-job-set", "jobs must be exactly", lambda d: d["probe"]["jobs"].update({"extra": {}})),
    _red("probe-job-key", "keys beyond", lambda d: _probe_job(d).update({"environment": "e"})),
    _red("probe-timeout", "timeout-minutes 5", lambda d: _probe_job(d).update({"timeout-minutes": 10})),
    _red("probe-run-line", "run lines drift", lambda d: _probe_job(d)["steps"][-1].update({"run": "echo"})),
    _red(
        "control-has-filter",
        "without the filter",
        lambda d: _probe_job(d, "egress-control")["steps"].insert(0, _filter_step()),
    ),
    _red(
        "template-literal-region-in-row",
        "names a region id",
        _templated(["sts.eu-west-2.amazonaws.com:443"], "sts.eu-west-2.amazonaws.com:443"),
    ),
    _red(
        "template-literal-region-in-workflow", "differ from the job's row", _templated(None, "sts.eu-west-2.amazonaws.com:443")
    ),
    _red(
        "template-foreign-expression",
        "expression other than needs",
        _templated(None, "sts.${{ vars.REGION }}.amazonaws.com:443"),
    ),
    _red(
        "template-job-not-in-needs",
        "not an aws-region action output of a needed job",
        lambda d: (_templated()(d), _job(d).update({"needs": []})),
    ),
    _red(
        "template-output-not-bound-to-the-action",
        "not an aws-region action output of a needed job",
        lambda d: (_templated()(d), d["keyed"]["jobs"]["keyprep"]["outputs"].update({"aws_region": "eu-west-2"})),
    ),
    _red(
        "template-two-in-one-entry",
        "more than one {aws_region}",
        _templated(["sts.{aws_region}.{aws_region}.amazonaws.com:443"]),
    ),
    _red("template-shape-check", "host:port", _templated(["sts.{aws-region}.amazonaws.com:443"], "sts.x.amazonaws.com:443")),
    _red("template-whole-label", "whole dot-delimited label", _templated(["sts.{aws_region}x:443"])),
    _red("template-extra-host", "outside sts and ssm", _templated([STS_T, "example.com:443"])),
    _red(
        "template-provider-host-off-the-tier-models",
        "provider hosts",
        _templated([STS_T, SSM_T, DEEPSEEK, "api.openai.com:443"], smoke=True),
    ),
    _red("template-provider-host-missing", "provider hosts", _templated([STS_T, SSM_T, DEEPSEEK], smoke=True)),
    _red(
        "template-prefix-without-an-entry",
        "no entry for the LiteLLM prefix",
        lambda d: (
            _templated([STS_T, SSM_T, DEEPSEEK, ANTHROPIC], smoke=True)(d),
            d["cfg"]["provider_hosts"].pop("anthropic/"),
        ),
    ),
    _red("template-anthropic-in-a-job-without-the-smoke", "outside sts and ssm", _templated([STS_T, ANTHROPIC])),
    _red("docker-after-and", "docker command", _insert(5, {"run": "x && docker build ."})),
    _red("docker-sudo", "docker command", _insert(5, {"run": "sudo docker ps"})),
    _red("docker-bash-c", "docker command", _insert(5, {"run": 'bash -c "docker run x"'})),
    _red("docker-sh-c", "docker command", _insert(5, {"run": "sh -c 'docker ps'"})),
    _red("docker-absolute-path", "docker command", _insert(5, {"run": "/usr/bin/docker run x"})),
    _red("docker-quoted", "docker command", _insert(5, {"run": '"docker" ps'})),
    _red("docker-backslash", "docker command", _insert(5, {"run": "\\docker ps"})),
    _red("docker-after-a-hash-in-quotes", "docker command", _insert(5, {"run": 'echo "#"; docker ps'})),
    _red("docker-on-a-continued-line", "docker command", _insert(5, {"run": "echo a \\\n  && docker ps"})),
    _red("agent-value-one-entry-per-line", "folded block", _smoke_filter("\n", trail="\n")),
    _red("agent-value-joined-by-a-tab", "folded block", _smoke_filter("\t")),
    _red("agent-value-joined-by-crlf", "folded block", _smoke_filter("\r\n")),
    _red("agent-value-joined-by-a-no-break-space", "non-ASCII", _smoke_filter("\u00a0")),
    _red("agent-port-zero", "port from 1 to 65535", _set_endpoints("github.com:0", ["github.com:0"])),
    _red("agent-port-too-large", "port from 1 to 65535", _set_endpoints("github.com:65536", ["github.com:65536"])),
    _red(
        "agent-port-arabic-indic-digits",
        "non-ASCII",
        _set_endpoints("github.com:\u0664\u0664\u0663", ["github.com:\u0664\u0664\u0663"]),
    ),
    _red("agent-port-not-a-number", "port from 1 to 65535", _set_endpoints("github.com:44x", ["github.com:44x"])),
    _red("agent-entry-with-two-colons", "port from 1 to 65535", _set_endpoints("github.com:4:43", ["github.com:4:43"])),
]


@pytest.mark.parametrize(
    ("lead", "joiner", "trail"),
    [("", " ", ""), (" \t\n", " ", "\n  "), ("", "  ", "")],
    ids=["single-spaces", "surrounding-whitespace", "double-spaces"],
)
def test_the_agents_single_line_forms_are_green(tmp_path: Path, lead: str, joiner: str, trail: str) -> None:
    want = [STS_T, SSM_T, DEEPSEEK, ANTHROPIC]
    value = lead + joiner.join(_expr(h) for h in want) + trail
    assert _problems(tmp_path, _templated(want, value, smoke=True)) == []


def test_one_entry_with_a_trailing_newline_is_green(tmp_path: Path) -> None:
    assert _problems(tmp_path, _templated([STS_T], _expr(STS_T) + "\n")) == []


def test_a_malformed_provider_hosts_map_is_refused(tmp_path: Path) -> None:
    problems = _problems(tmp_path, lambda d: d["cfg"].update({"provider_hosts": {"deepseek/": 1}}))
    assert any("provider_hosts must map" in p for p in problems)


def test_a_missing_inference_provider_contract_is_refused_for_a_smoke_job(tmp_path: Path) -> None:
    root = _tree(tmp_path, _templated([STS_T, SSM_T, DEEPSEEK, ANTHROPIC], smoke=True))
    (root / v.INFERENCE_PROVIDER).unlink()
    assert any("does not give the tier models" in p for p in v.check_tree(root)[0])


def test_a_filter_with_value_other_than_endpoints_may_not_hold_an_expression(tmp_path: Path) -> None:
    problems = _problems(tmp_path, _set_with("egress-policy", "${{ inputs.p }}"))
    assert any("other than allowed-endpoints holds an expression" in p for p in problems)


def test_a_docker_path_segment_is_not_a_docker_command(tmp_path: Path) -> None:
    run = 'pip install -r "$GITHUB_WORKSPACE/main/docker/persona/requirements-persona.txt"'
    assert _problems(tmp_path, _insert(5, {"run": run})) == []
    assert _problems(tmp_path, _insert(5, {"run": "echo hi  # docker ps"})) == []


def test_the_templated_fixture_base_is_green(tmp_path: Path) -> None:
    assert _problems(tmp_path, _templated()) == []
    assert _problems(tmp_path, _templated([STS_T, SSM_T, DEEPSEEK, ANTHROPIC], smoke=True)) == []


def test_a_refusal_row_with_the_anthropic_host_is_red(tmp_path: Path) -> None:
    assert any("outside sts and ssm" in p for p in _problems(tmp_path, _templated([STS_T, ANTHROPIC])))


def test_the_live_tree_is_green() -> None:
    problems, examined = v.check_tree(LIVE)
    assert problems == [] and examined >= 4


def test_filter_pin_is_a_default_route_interface_release() -> None:
    filt = yaml.safe_load((LIVE / "config" / "persona_verdict_egress.yaml").read_text(encoding="utf-8"))["filter"]
    assert (filt["sha"], filt["version"]) == (SHA, "v2.24.0")
    agent = "21d86ce20f85e638be45577c89008a55cad976515dd2a784cfd0ee6389be5445"  # pragma: allowlist secret
    assert filt["agent_sha256"] == agent


def test_the_good_tree_passes(tmp_path: Path) -> None:
    assert _problems(tmp_path, None) == []


@pytest.mark.parametrize(("edit", "message"), RED)
def test_each_red_fixture_fails_with_its_message(tmp_path: Path, edit: Callable[[Docs], None], message: str) -> None:
    problems = _problems(tmp_path, edit)
    assert any(message in p for p in problems), problems
    assert all(isinstance(p, str) for p in problems)


def test_a_job_overriding_a_workflow_level_id_token_stays_uncovered(tmp_path: Path) -> None:
    edit = _unrowed(_plain_job(permissions={"contents": "read"}), {"permissions": {"id-token": "write"}})
    assert _problems(tmp_path, edit) == []


def test_a_job_whose_only_secret_is_the_github_token_stays_uncovered(tmp_path: Path) -> None:
    assert _problems(tmp_path, _unrowed(_plain_job(env={"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}))) == []


def test_a_checkout_ref_of_github_sha_is_allowed(tmp_path: Path) -> None:
    assert _problems(tmp_path, _checkout_with(ref="${{ github.sha }}")) == []


def test_a_wildcard_residual_is_allowed_in_a_job_that_moves_an_artifact(tmp_path: Path) -> None:
    def edit(d: Docs) -> None:
        _wildcard(d)
        _job(d)["steps"].insert(5, {"uses": "actions/upload-artifact@" + "c" * 40})

    assert _problems(tmp_path, edit) == []


def test_a_missing_probe_workflow_is_reported(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / v.PROBE).unlink()
    assert any("is missing" in p for p in v.check_tree(root)[0])


def test_a_missing_or_unparseable_list_file_is_reported(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    (root / v.list_rel()).write_text("a: [", encoding="utf-8")
    assert any("does not parse" in p for p in v.check_tree(root)[0])
    (root / v.list_rel()).unlink()
    assert any("does not parse" in p for p in v.check_tree(root)[0])


def test_a_row_for_a_missing_workflow_is_reported(tmp_path: Path) -> None:
    def edit(d: Docs) -> None:
        d["keyed"] = None
        d["cfg"]["jobs"].pop(KEYED)
        d["cfg"]["jobs"][".github/workflows/persona-verdict-none.yml"] = {"j": ["a.com:443"]}

    assert any("names no existing covered job" in p for p in _problems(tmp_path, edit))


def test_the_registered_check_reports_problems_and_declares_what_it_examined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, str]] = []
    monkeypatch.setattr(registry, "examined", lambda n, unit="": seen.append((n, unit)))
    monkeypatch.setattr(_common, "ROOT", _tree(tmp_path, _no_row))
    failed: list[str] = []
    v.validate_persona_verdict_egress(failed)
    assert failed and seen and seen[0][1] == "workflows"
    monkeypatch.setattr(_common, "ROOT", LIVE)
    failed.clear()
    v.validate_persona_verdict_egress(failed)
    assert failed == []


def test_the_check_is_registered() -> None:
    assert registry.resolve("validate_persona_verdict_egress") is v.validate_persona_verdict_egress


@pytest.mark.parametrize(
    "raw", ["", " ", ":", "::", "a:", ":443", "\x00", "a:\ud800", "\u0085", "h:99999999999999999999", "\x1c"]
)
def test_the_endpoint_split_never_raises(raw: str) -> None:
    listed, problems = v._tokenised_endpoints("w", raw, {"jobs": {}}, {})
    assert isinstance(listed, set) and isinstance(problems, list)


def test_role_host_map_passed_to_container(monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[3]
    data = yaml.safe_load((root / v.list_rel()).read_text(encoding="utf-8"))
    hosts, problems = v._provider_hosts_expected(root, data)
    assert problems == [] and hosts == {
        "primary": "api.deepseek.com:443",
        "warm_fetched_escape_hatch": "api.anthropic.com:443",
    }
    shared = {**data, "provider_hosts": {"deepseek/": "h:443", "anthropic/": "h:443"}}
    assert any("share a provider host" in p for p in v._provider_hosts_expected(root, shared)[1])


_VERDICT = ".github/workflows/persona-verdict.yml"
_STAGING = "{data_lake_bucket}.s3.{aws_region}.amazonaws.com:443"


def _rewrite_workflow(root: Path, old: str, new: str) -> None:
    path = root / _VERDICT
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_bucket_form_red_cases_through_check_tree(tmp_path: Path) -> None:
    host = "agent-platform-data-lake.s3.${{ needs.keyprep.outputs.aws_region }}.amazonaws.com:443"
    cases = {
        "wrong-bucket": ("agent-platform-data-lake.s3.", "other-bucket.s3."),
        "raw-bucket-token": (host, "{data_lake_bucket}.s3.${{ needs.keyprep.outputs.aws_region }}.amazonaws.com:443"),
        "raw-region-token": (host, "agent-platform-data-lake.s3.{aws_region}.amazonaws.com:443"),
    }
    for name, (old, new) in cases.items():
        root = _tree(tmp_path / name, None)
        _rewrite_workflow(root, old, new)
        assert v.check_tree(root)[0], name


def test_bucket_token_in_a_non_leading_label_is_refused(tmp_path: Path) -> None:
    def edit(d: Docs) -> None:
        d["cfg"]["jobs"][_VERDICT]["run"].append("x." + _STAGING)

    assert any("whole leading label" in p for p in _problems(tmp_path, edit))


def test_bucket_token_outside_run_rows_is_refused(tmp_path: Path) -> None:
    def post(d: Docs) -> None:
        d["cfg"]["jobs"][_VERDICT]["post"].append(_STAGING)

    def residual(d: Docs) -> None:
        d["cfg"]["wildcard_residuals"].append(_STAGING)

    for name, edit in {"post-row": post, "residual": residual}.items():
        assert any("data-lake bucket host" in p for p in _problems(tmp_path / name, edit)), name


def test_bucket_host_in_the_post_filter_is_refused(tmp_path: Path) -> None:
    region = "${{ needs.keyprep.outputs.aws_region }}"
    tail = f"ssm.{region}.amazonaws.com:443\n          disable-telemetry"
    host = f"agent-platform-data-lake.s3.{region}.amazonaws.com:443"
    filter_only = _tree(tmp_path / "filter-only", None)
    _rewrite_workflow(filter_only, tail, f"ssm.{region}.amazonaws.com:443 {host}\n          disable-telemetry")
    assert any("differ from the job's row" in p for p in v.check_tree(filter_only)[0])

    def row(d: Docs) -> None:
        d["cfg"]["jobs"][_VERDICT]["post"].append(_STAGING)

    both = _tree(tmp_path / "row-and-filter", row)
    _rewrite_workflow(both, tail, f"ssm.{region}.amazonaws.com:443 {host}\n          disable-telemetry")
    problems = v.check_tree(both)[0]
    assert any("only in" in p and "post" in p for p in problems), problems
    assert not any("differ from the job's row" in p and "::post" in p for p in problems)
