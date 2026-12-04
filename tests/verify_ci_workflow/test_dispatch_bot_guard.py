"""Deny-by-default refusal-guard classification (Decision 267 clause 3, PLAN-scheduled-workflow-dispatch PR 2).

Every workflow declaring workflow_dispatch is either a register workflow (the scheduled workflow dispatcher may start
it) or refuses a workflow_dispatch run whose github.actor is the dispatcher App's bot on each root job and each job
whose if calls a status function. Register workflows keep their cron, never name the bot, and stay deterministic
(Decision 205 cl.1).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Iterator, NamedTuple

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_WORKFLOWS = _REPO / ".github" / "workflows"
_REGISTER = yaml.safe_load((_REPO / "config/lambda/scheduled_workflow_dispatcher/schedules.yaml").read_text(encoding="utf-8"))
BOT = _REGISTER["app"]["bot_login"]
REGISTER_WORKFLOWS = {row["workflow"] for row in _REGISTER["schedules"].values()}
_STATUS = re.compile(r"\b(always|cancelled|failure|success)\(\)")
_LLM_RUN = re.compile(r"\bclaude\s+(-p|--print)\b|scripts\.llm|run_persona|litellm")
_LLM_SECRET = re.compile(r"secrets\.[A-Za-z0-9_]*(CLAUDE|ANTHROPIC|DEEPSEEK|OPENAI)", re.IGNORECASE)


def guard_expr(bot: str) -> str:
    return f"(github.event_name != 'workflow_dispatch' || github.actor != '{bot}')"


def _load(text: str) -> dict[str, Any]:
    return yaml.load(text, Loader=yaml.BaseLoader)


def _triggers(doc: dict[str, Any]) -> set[str]:
    on = doc.get("on")
    if isinstance(on, str):
        return {on}
    return set(on or [])


def _normalise(expr: str) -> str:
    text = " ".join(expr.split())
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    return text


def _closes_at_end(text: str, open_index: int) -> bool:
    depth = 0
    quoted = False
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "'":
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
            if depth == 0:
                return index == len(text) - 1
    return False


def guard_problems(doc: dict[str, Any], bot: str) -> list[str]:
    guard = guard_expr(bot)
    problems = []
    for name, job in (doc.get("jobs") or {}).items():
        cond = job.get("if")
        if job.get("needs") and not (cond and _STATUS.search(cond)):
            continue
        text = _normalise(cond or "")
        if text != guard and not (text.startswith(guard + " && (") and _closes_at_end(text, len(guard) + 4)):
            problems.append(name)
    return problems


_EXPR = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
_STR = re.compile(r"'(?:[^']|'')*'")
_REF = re.compile(
    r"(?<![\w.\-])(github|inputs|secrets|vars|runner|env|steps|needs|matrix|job|strategy|jobs)\b((?:\s*\.\s*[\w*-]+|\s*\[[^\]]*\])*)"
)
_SEG = re.compile(r"\.\s*([\w*-]+)")
_GITHUB_OK = frozenset({"repository", "sha", "ref", "ref_name", "run_id", "run_attempt", "server_url", "workspace", "token"})
_REGION = frozenset({"AWS_REGION", "AWS_DEFAULT_REGION"})
_REGION_LINE = re.compile(r"AWS_(?:DEFAULT_)?REGION[^\n]*GITHUB_ENV|GITHUB_ENV[^\n]*AWS_(?:DEFAULT_)?REGION")
_REGION_ASSIGN = re.compile(r"^\s*AWS_(?:DEFAULT_)?REGION=", re.MULTILINE)


class _Ref(NamedTuple):
    root: str
    segs: list[str]
    bracket: bool


def _refs(expr: str) -> list[_Ref]:
    return [_Ref(m[1], _SEG.findall(m[2]), "[" in m[2]) for m in _REF.finditer(_STR.sub("''", expr))]


def _names_event_inputs(ref: _Ref) -> bool:
    return ref.root == "github" and (
        not ref.segs or ref.bracket or ref.segs == ["event"] or ref.segs[:2] == ["event", "inputs"]
    )


def _names_inputs(ref: _Ref) -> bool:
    return ref.root == "inputs" or _names_event_inputs(ref)


def _walk(node: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, path + (str(key),))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk(value, path + (index,))
    else:
        yield path, str(node)


def _env_blocks(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "env" and isinstance(value, dict):
                yield value
            yield from _env_blocks(value)
    elif isinstance(node, list):
        for value in node:
            yield from _env_blocks(value)


def _jobs(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [job for job in (doc.get("jobs") or {}).values() if isinstance(job, dict)]


def _steps(doc: dict[str, Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for job in _jobs(doc):
        steps.extend(s for s in job.get("steps") or [] if isinstance(s, dict))
        if job.get("uses"):
            steps.append({"uses": job["uses"], "with": job.get("with")})
    steps.extend(s for s in (doc.get("runs") or {}).get("steps") or [] if isinstance(s, dict))
    return steps


def _bodies(doc: dict[str, Any], root: Path) -> tuple[list[tuple[dict[str, Any], str]], list[str]]:
    found: list[tuple[dict[str, Any], str]] = []
    missing: list[str] = []
    seen: set[str] = set()
    todo = [str(s["uses"]) for s in _steps(doc) if str(s.get("uses", "")).startswith("./")]
    while todo:
        uses = todo.pop()
        if uses in seen:
            continue
        seen.add(uses)
        base = root / uses[2:]
        candidates = [base] if uses.startswith("./.github/workflows/") else [base / "action.yml", base / "action.yaml"]
        path = next((c for c in candidates if c.is_file()), None)
        if path is None:
            missing.append(uses)
            continue
        text = path.read_text(encoding="utf-8")
        body = _load(text)
        found.append((body, text))
        todo.extend(str(s["uses"]) for s in _steps(body) if str(s.get("uses", "")).startswith("./"))
    return found, missing


def _ref_problem(ref: _Ref, body: bool, env_state: Callable[[str], str | None]) -> str | None:
    one = len(ref.segs) == 1 and not ref.bracket
    if ref.root == "env":
        return env_state(ref.segs[0]) if one else "expression in code"
    if ref.root == "github":
        ok = one and (ref.segs[0] in _GITHUB_OK or (body and ref.segs[0] == "action_path"))
    elif ref.root in {"secrets", "vars", "runner"}:
        ok = one
    else:
        ok = ref.root == "inputs" and body and one
    return None if ok else "expression in code"


def _code_problems(value: str, body: bool, env_state: Callable[[str], str | None]) -> list[str]:
    found = ["expression in code"] if value.count("${{") != len(_EXPR.findall(value)) else []
    for expr in _EXPR.findall(value):
        found.extend(p for ref in _refs(expr) if (p := _ref_problem(ref, body, env_state)))
    return found


def _env_rules(docs: list[tuple[dict[str, Any], bool]]) -> Callable[[str], str | None]:
    defs: dict[str, list[tuple[str, bool]]] = {}
    for doc, body in docs:
        for block in _env_blocks(doc):
            for name, value in block.items():
                defs.setdefault(str(name), []).append((str(value), body))
    unsafe: set[str] = set()

    def state(name: str) -> str | None:
        if name in unsafe:
            return "expression in code"
        return None if name in defs or name in _REGION else "env without a visible definer"

    changed = True
    while changed:
        changed = False
        for name, values in defs.items():
            if name not in unsafe and any(_code_problems(v, b, state) for v, b in values):
                unsafe.add(name)
                changed = True
    return state


def _sink_problems(doc: dict[str, Any], body: bool) -> list[str]:
    found = []
    for path, value in _walk(doc):
        in_env = len(path) > 1 and path[-2] == "env" and "with" not in path
        if in_env or path[-1] == "if":
            continue
        for expr in _EXPR.findall(value):
            names = _names_event_inputs if body else _names_inputs
            if any(names(ref) for ref in _refs(expr)):
                found.append("input sink")
    return found


def _third_party_with_problems(values: list[str], body: bool, env_state: Callable[[str], str | None]) -> list[str]:
    found = []
    for value in values:
        if value.count("${{") != len(_EXPR.findall(value)):
            found.append("expression in code")
        for expr in _EXPR.findall(value):
            for ref in _refs(expr):
                if _names_event_inputs(ref) or (ref.root == "inputs" and not body):
                    found.append("third-party with")
                elif ref.root == "env" and (problem := env_state(ref.segs[0] if ref.segs else "")):
                    found.append(problem)
    return found


def _step_problems(doc: dict[str, Any], body: bool, env_state: Callable[[str], str | None]) -> list[str]:
    found = []
    for step in _steps(doc):
        uses, run = str(step.get("uses", "")), str(step.get("run", ""))
        with_ = step.get("with") or {}
        values = [str(v) for v in with_.values()] if isinstance(with_, dict) else []
        if "claude-code-action" in uses:
            found.append("claude-code-action")
        if _LLM_RUN.search(run):
            found.append("llm run")
        if run and (_REGION_LINE.search(run) or ("GITHUB_ENV" in run and _REGION_ASSIGN.search(run))):
            found.append("region rewritten")
        if run:
            found.extend(_code_problems(run, body, env_state))
        if uses.startswith(("actions/github-script", "./")):
            for value in values:
                found.extend(_code_problems(value, body, env_state))
        else:
            found.extend(_third_party_with_problems(values, body, env_state))
    return found


def register_problems(doc: dict[str, Any], text: str, bot: str, root: Path = _REPO) -> list[str]:
    problems = []
    if bot in text or bot.removesuffix("[bot]") in text:
        problems.append("names the bot")
    triggers = _triggers(doc)
    if "workflow_dispatch" not in triggers:
        problems.append("no workflow_dispatch")
    if "schedule" not in triggers:
        problems.append("no on.schedule")
    bodies, missing = _bodies(doc, root)
    problems.extend(f"action body missing {uses}" for uses in missing)
    docs = [(doc, text, False)] + [(b, t, True) for b, t in bodies]
    env_state = _env_rules([(d, body) for d, _, body in docs])
    for current, current_text, body in docs:
        if _LLM_SECRET.search(current_text):
            problems.append("llm secret")
        if any(job.get("secrets") == "inherit" for job in _jobs(current)):
            problems.append("secrets inherit")
        problems.extend(_step_problems(current, body, env_state))
        problems.extend(_sink_problems(current, body))
    return problems


def _dispatchable() -> list[Path]:
    return [p for p in sorted(_WORKFLOWS.glob("*.yml")) if "workflow_dispatch" in _triggers(_load(p.read_text()))]


@pytest.mark.parametrize("path", _dispatchable(), ids=lambda p: p.name)
def test_dispatchable_workflow_is_registered_or_guarded(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    doc = _load(text)
    if path.name in REGISTER_WORKFLOWS:
        assert register_problems(doc, text, BOT) == []
    else:
        assert guard_problems(doc, BOT) == []


def test_every_register_row_names_an_existing_workflow() -> None:
    for workflow in REGISTER_WORKFLOWS:
        assert (_WORKFLOWS / workflow).is_file(), workflow


_GUARD = guard_expr(BOT)


@pytest.mark.parametrize(
    "jobs",
    [
        "  a:\n    runs-on: x\n",
        f"  a:\n    if: {_GUARD}\n    runs-on: x\n  b:\n    needs: a\n    if: always()\n",
        "  a:\n    if: (github.event_name != 'workflow_dispatch' || github.actor != 'someone[bot]')\n",
        f"  a:\n    if: (github.ref == 'refs/heads/main') && {_GUARD}\n",
        f"  a:\n    if: github.actor != '{BOT}'\n",
        f"  a:\n    if: {_GUARD} && (github.ref == 'refs/heads/main') || (github.event_name == 'workflow_dispatch')\n",
        f"  a:\n    if: {_GUARD} && (github.ref == 'x'\n",
    ],
    ids=["unguarded", "always-job-unguarded", "other-login", "wrong-position", "actor-only", "or-escape", "unclosed"],
)
def test_guard_red_cases(jobs: str) -> None:
    doc = _load(f"on:\n  workflow_dispatch:\njobs:\n{jobs}")
    assert guard_problems(doc, BOT)


def test_guard_green_cases() -> None:
    jobs = f"  a:\n    if: {_GUARD}\n  b:\n    needs: a\n    if: ${{{{ {_GUARD} && (always()) }}}}\n  c:\n    needs: a\n"
    assert guard_problems(_load(f"on:\n  workflow_dispatch:\njobs:\n{jobs}"), BOT) == []


_REG_BASE = "on:\n  workflow_dispatch:\n  schedule:\n    - cron: '0 * * * *'\njobs:\n  a:\n    steps:\n"


@pytest.mark.parametrize(
    "text",
    [
        _REG_BASE + f"      - run: echo {BOT}\n",
        "on:\n  workflow_dispatch:\njobs:\n  a:\n    steps:\n      - run: echo hi\n",
        _REG_BASE + "      - run: claude -p hello\n",
        _REG_BASE + "      - uses: anthropics/claude-code-action@v1\n",
        _REG_BASE + "      - run: x\n        env:\n          K: ${{ secrets.ANTHROPIC_API_KEY }}\n",
    ],
    ids=["names-bot", "no-schedule", "claude-print", "claude-action", "anthropic-secret"],
)
def test_register_red_cases(text: str) -> None:
    assert register_problems(_load(text), text, BOT)


def test_register_green_case() -> None:
    text = _REG_BASE + "      - run: echo hi\n"
    assert register_problems(_load(text), text, BOT) == []


def test_every_scheduled_workflow_is_a_register_row() -> None:
    scheduled = {
        p.name for p in sorted(_WORKFLOWS.glob("*.yml")) if "schedule" in _triggers(_load(p.read_text(encoding="utf-8")))
    }
    assert scheduled - REGISTER_WORKFLOWS == set()


_HEAD = "on:\n  workflow_dispatch:\n    inputs:\n      x:\n        type: string\n  schedule:\n    - cron: '0 * * * *'\n"


def _wf(job_body: str, head: str = _HEAD) -> str:
    return head + "jobs:\n  a:\n    runs-on: ubuntu-latest\n" + job_body


def _problems(text: str, root: Path = _REPO) -> list[str]:
    return register_problems(_load(text), text, BOT, root)


def _action(root: Path, name: str, body: str) -> str:
    folder = root / ".github" / "actions" / name
    folder.mkdir(parents=True)
    (folder / "action.yml").write_text(f"name: {name}\nruns:\n  using: composite\n  steps:\n{body}", encoding="utf-8")
    return f"./.github/actions/{name}"


def test_register_red_case_job_env_llm_secret() -> None:
    text = _wf("    env:\n      K: ${{ secrets.ANTHROPIC_API_KEY }}\n    steps:\n      - run: echo hi\n")
    assert "llm secret" in _problems(text)


def test_register_red_case_workflow_env_llm_secret() -> None:
    text = _wf("    steps:\n      - run: echo hi\n", head="env:\n  K: ${{ secrets.DEEPSEEK_API_KEY }}\n" + _HEAD)
    assert "llm secret" in _problems(text)


def test_register_red_case_run_llm_secret() -> None:
    text = _wf("    steps:\n      - run: K=${{ secrets.ANTHROPIC_API_KEY }} tool\n")
    assert "llm secret" in _problems(text)


def test_register_red_case_secrets_inherit() -> None:
    text = _wf("    steps:\n      - run: echo hi\n  b:\n    uses: ./.github/workflows/x.yml\n    secrets: inherit\n")
    assert "secrets inherit" in _problems(text)


def test_register_red_case_reusable_secrets_map(tmp_path: Path) -> None:
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "x.yml").write_text(
        "on:\n  workflow_call:\njobs:\n  z:\n    runs-on: x\n    steps:\n      - run: echo hi\n", encoding="utf-8"
    )
    text = _wf(
        "    steps:\n      - run: echo hi\n  b:\n    uses: ./.github/workflows/x.yml\n"
        "    secrets:\n      k: ${{ secrets.ANTHROPIC_API_KEY }}\n"
    )
    assert "llm secret" in _problems(text, tmp_path)


@pytest.mark.parametrize(
    "step",
    [
        "      - run: echo ${{ inputs.x }}\n",
        "      - run: echo ${{ inputs['x'] }}\n",
        "      - run: echo ${{ toJSON(inputs) }}\n",
        "      - run: echo ${{ github.event.inputs.x }}\n",
        "      - id: a\n        run: echo ${{ steps.a.outputs.b }}\n",
        "      - run: echo ${{ needs.a.outputs.b }}\n",
        "      - run: echo ${{ matrix.x }}\n",
        "      - env:\n          X: ${{ inputs.x }}\n        run: echo ${{ env.X }}\n",
        "      - uses: actions/github-script@v7\n        with:\n          script: core.info('${{ inputs.x }}')\n",
        "      - uses: ./.github/actions/aws-region\n        with:\n          working-directory: ${{ inputs.x }}\n",
        "      - run: echo ${{ github.repository\n",
    ],
    ids=[
        "inputs-dot",
        "inputs-bracket",
        "to-json-inputs",
        "event-inputs",
        "steps-output",
        "needs-output",
        "matrix",
        "env-from-input",
        "github-script",
        "local-action-with",
        "unclosed",
    ],
)
def test_register_red_case_expression_in_code(step: str) -> None:
    assert "expression in code" in _problems(_wf("    steps:\n" + step))


def test_register_green_case_allowed_expressions() -> None:
    steps = (
        "      - env:\n          LIT: fixed\n          X: ${{ inputs.x }}\n        run: |\n"
        "          echo ${{ github.repository }} ${{ secrets.TOKEN_A }} ${{ vars.V }} ${{ env.LIT }} ${{ runner.os }}\n"
        '          echo "$X"\n'
    )
    assert _problems(_wf("    steps:\n" + steps)) == []


def test_register_red_case_github_env_route() -> None:
    steps = (
        '      - env:\n          Y: ${{ inputs.x }}\n        run: echo "X=$Y" >> "$GITHUB_ENV"\n'
        "      - run: echo ${{ env.X }}\n"
    )
    assert "env without a visible definer" in _problems(_wf("    steps:\n" + steps))


def test_register_red_case_env_without_visible_definer() -> None:
    assert "env without a visible definer" in _problems(_wf("    steps:\n      - run: echo ${{ env.X }}\n"))


def test_register_red_case_action_body_reads_event(tmp_path: Path) -> None:
    uses = _action(tmp_path, "evil", "    - shell: bash\n      run: echo ${{ github.event.inputs.x }}\n")
    problems = _problems(_wf(f"    steps:\n      - uses: {uses}\n"), tmp_path)
    assert "expression in code" in problems


def test_register_red_case_nested_action_body(tmp_path: Path) -> None:
    inner = _action(tmp_path, "inner", "    - shell: bash\n      run: echo ${{ github.event.inputs.x }}\n")
    outer = _action(tmp_path, "outer", f"    - uses: {inner}\n")
    problems = _problems(_wf(f"    steps:\n      - uses: {outer}\n"), tmp_path)
    assert "expression in code" in problems


def test_register_green_case_action_body_inputs(tmp_path: Path) -> None:
    body = "    - shell: bash\n      run: cd ${{ inputs.working-directory }} && bash ${{ github.action_path }}/x.sh\n"
    uses = _action(tmp_path, "good", body)
    assert _problems(_wf(f"    steps:\n      - uses: {uses}\n"), tmp_path) == []


def test_register_red_case_third_party_with_reads_inputs() -> None:
    step = "      - uses: actions/checkout@v4\n        with:\n          ref: ${{ inputs.ref }}\n"
    assert "third-party with" in _problems(_wf("    steps:\n" + step))


def test_register_green_case_third_party_with() -> None:
    steps = (
        "      - uses: aws-actions/configure-aws-credentials@v4\n        with:\n          aws-region: ${{ env.AWS_REGION }}\n"
        "      - uses: actions/checkout@v4\n        with:\n          ref: ${{ needs.a.outputs.sha }}\n"
    )
    assert _problems(_wf("    steps:\n" + steps)) == []


@pytest.mark.parametrize(
    "job_body",
    [
        "    container:\n      image: ${{ inputs.x }}\n    steps:\n      - run: echo hi\n",
        "    container:\n      image: ${{ github.event['inputs']['x'] }}\n    steps:\n      - run: echo hi\n",
        "    services:\n      s:\n        image: ${{ inputs.x }}\n    steps:\n      - run: echo hi\n",
        "    runs-on: ${{ inputs.x }}\n    steps:\n      - run: echo hi\n",
        "    defaults:\n      run:\n        working-directory: ${{ inputs.x }}\n    steps:\n      - run: echo hi\n",
        "    steps:\n      - working-directory: ${{ inputs.x }}\n        run: echo hi\n",
        "    steps:\n      - run: echo hi\n        name: ${{ toJSON(github) }}\n",
    ],
    ids=[
        "container",
        "container-event-bracket",
        "services",
        "runs-on",
        "defaults-run",
        "step-working-directory",
        "to-json-github",
    ],
)
def test_register_red_case_input_outside_env_and_if(job_body: str) -> None:
    assert "input sink" in _problems(_wf(job_body))


def test_register_red_case_input_in_docker_action_args(tmp_path: Path) -> None:
    folder = tmp_path / ".github" / "actions" / "dock"
    folder.mkdir(parents=True)
    (folder / "action.yml").write_text(
        "name: dock\nruns:\n  using: docker\n  image: Dockerfile\n  args:\n    - ${{ github.event.inputs.x }}\n",
        encoding="utf-8",
    )
    problems = _problems(_wf("    steps:\n      - uses: ./.github/actions/dock\n"), tmp_path)
    assert "input sink" in problems


def test_register_red_case_region_rewritten_through_github_env() -> None:
    steps = '      - run: echo "AWS_REGION=us-east-1" >> "$GITHUB_ENV"\n'
    assert "region rewritten" in _problems(_wf("    steps:\n" + steps))


def test_register_green_case_inputs_in_env_and_if() -> None:
    steps = "      - if: inputs.x == 'a'\n        env:\n          X: ${{ inputs.x }}\n        run: echo \"$X\"\n"
    assert _problems(_wf("    steps:\n" + steps)) == []
