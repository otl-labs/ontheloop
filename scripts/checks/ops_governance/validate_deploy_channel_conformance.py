"""Deploy-channel conformance staleness gate (Decision 104, Decision 125/126).

Compares the ACTUAL terraform/personal state (does each Lambda's aws_lambda_function resource
carry lifecycle { ignore_changes = [source_code_hash] }?) against the textual SoT surfaces that
describe it -- docs/contracts/build-lambda.yaml's deploy_channels + docs/contracts/
environment-taxonomy.yaml's typed conformance.ducklake_class / conformance.prod_class fields --
and fails if either has drifted from reality. This is the guard against the #544 drift class: the
code shipped decoupled but the docs kept describing it as coupled.

Covers TWO classes, each with its own actual-state scan + typed conformance field (T2.43
extension; CFG-11 conversion repointed the taxonomy read from prose-paragraph regex matching to
the typed field):
  - ducklake (terraform/personal/ducklake*.tf; build-lambda.yaml deploy_channels.ducklake_functions;
    environment-taxonomy.yaml's conformance.ducklake_class -- the ORIGINAL, unwidened check).
  - prod (every other terraform/personal/*.tf;
    build-lambda.yaml deploy_channels.prod_functions;
    environment-taxonomy.yaml's conformance.prod_class). The prod class
    additionally gets a completeness check (governed_channel + break_glass_only both populated)
    since its channel_class value ("decoupled_build_pipeline") does not use the ducklake class's
    _decoupled/_coupled suffix convention, so there is no channel_class-vs-actual comparison to
    make for it.

Three further legs hold copies that cannot read the contract equal to it (Decision 301 cl.4):
the Lambda runtime in every terraform/**/*.tf against build-lambda.yaml lambda_runtime; the
prod function names (data-pipeline manifest, deploy-prod-lambdas.yml, prod Terraform function_name)
against deploy_targets.prod_functions, as equal sets; and the ducklake*.tf function names against
deploy_targets.ducklake_function_zip_keys. Each class's Terraform may also declare the functions in its
<class>_awaiting_wiring, which exist before the deploy list can name them (a listed function that does
not exist fails its deploy); the manifest and the workflow may not name those.
The ducklake names come from terraform/personal only: the telemetry content reader (terraform/bootstrap)
ships through its own operator-gated channel (Decision 272) and is deliberately absent from the map.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml

from scripts.checks import _common, registry
from scripts.checks.ops_governance._deploy_channel_tf import lambda_functions, local_values, plain_string
from scripts.ci.terraform_hcl_lexer import LexRefusal, Token, lex

_DUCKLAKE_TF_GLOB = "ducklake*.tf"

_PROD_CHANNEL_KEYS = ("prod_functions",)

_RUNTIME_ATTR_RE = re.compile(r"^\s*runtime\s*=\s*(.+?)\s*$", re.MULTILINE)
_COMPAT_RE = re.compile(r"^\s*compatible_runtimes\s*=\s*(\[[^\]]*\]|\S+)", re.MULTILINE)
_RUNTIME_LITERAL_RE = re.compile(r"^python3\.[0-9]+$")
_FRESHNESS_MARK = "deploy_gate freshness --channel prod"
_FUNCTION_NAME_ARG_RE = re.compile(r"--function-name(?:=|\s+)(\S+)")
_PROD_NAME_RE = re.compile(r"agent-platform-[\w-]+")
_REC_ID_RE = re.compile(r"^rec-[0-9]+$")
# date.fromisoformat also accepts 20261224 and 2026-W52-4, which the contract does not document.
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _class_tf_paths(class_label: str) -> list[Path]:
    """The terraform/personal files of one class: ducklake*.tf, or for prod every other .tf file."""
    if class_label not in ("ducklake", "prod"):
        raise ValueError(f"unknown Lambda class {class_label!r}")
    personal = _common.ROOT / "terraform" / "personal"
    ducklake = set(personal.glob(_DUCKLAKE_TF_GLOB))
    return sorted(ducklake if class_label == "ducklake" else set(personal.glob("*.tf")) - ducklake)


def _class_tokens(failed: list[str], class_label: str) -> dict[str, list[Token]] | None:
    """{file name: its tokens} for the class's files, or None with a failure appended."""
    tokens: dict[str, list[Token]] = {}
    for path in _class_tf_paths(class_label):
        try:
            tokens[path.name] = lex(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            failed.append(f"Deploy-channel conformance: cannot read {path}: {exc}")
            return None
        except LexRefusal as exc:
            failed.append(f"Deploy-channel conformance: cannot parse {path.name}:{exc.line} ({exc.rule}).")
            return None
    return tokens


def _actual_decoupled_state(failed: list[str], class_label: str = "ducklake") -> bool | None:
    """Scan the class's terraform/personal files (_class_tf_paths) for aws_lambda_function resources.

    Returns True if every found function is decoupled (ignore_changes=[source_code_hash]),
    False if every found function is coupled (none carry it), or None (with a failure
    appended) if no functions were found or the state is a partial/mixed rollout --
    neither is a state the two textual SoT surfaces can validly agree with.
    """
    files = _class_tokens(failed, class_label)
    if files is None:
        return None
    functions = [(name, function) for name, tokens in files.items() for function in lambda_functions(tokens)]
    total_count = len(functions)
    coupled = [f"{function.label} ({name})" for name, function in functions if not function.decoupled]
    decoupled_count = total_count - len(coupled)

    if total_count == 0:
        failed.append(
            f"Deploy-channel conformance: no aws_lambda_function resources found in terraform/personal's {class_label} "
            "files -- cannot determine their actual coupling state."
        )
        return None
    if 0 < decoupled_count < total_count:
        failed.append(
            f"Deploy-channel conformance: {decoupled_count}/{total_count} {class_label} "
            "aws_lambda_function resources carry ignore_changes=[source_code_hash] -- "
            f"partial rollout is not a state either textual SoT can validly describe. Without it: {', '.join(coupled)}."
        )
        return None
    return decoupled_count == total_count


def _load_mapping(failed: list[str], path: Path) -> dict | None:
    """The YAML mapping in path ({} when it holds anything else), or None with a failure appended. YAML raises a plain
    ValueError for an impossible date such as 2026-13-01."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        failed.append(f"Deploy-channel conformance: cannot read/parse {path}: {exc}")
        return None
    return data if isinstance(data, dict) else {}


def _section(data: object, *keys: str) -> dict:
    """The mapping under keys, or {} where a level is missing, empty or no mapping."""
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


def _doc_state_from_channel_class(failed: list[str]) -> bool | None:
    """Parse build-lambda.yaml's deploy_channels.ducklake_functions.channel_class.

    Returns True for a channel_class ending in '_decoupled', False for one ending in
    '_coupled' (checked in that order since 'decoupled' ends in 'coupled' as a
    substring -- the '_decoupled' suffix match must run first), or None (with a
    failure appended) on a missing/unparseable/unrecognised value.
    """
    path = _common.ROOT / "docs" / "contracts" / "build-lambda.yaml"
    data = _load_mapping(failed, path)
    if data is None:
        return None
    channel_class = _section(data, "deploy_channels", "ducklake_functions").get("channel_class")
    if not isinstance(channel_class, str) or not channel_class:
        failed.append(f"Deploy-channel conformance: {path} missing deploy_channels.ducklake_functions.channel_class.")
        return None
    if channel_class.endswith("_decoupled"):
        return True
    if channel_class.endswith("_coupled"):
        return False
    failed.append(
        f"Deploy-channel conformance: {path} channel_class {channel_class!r} does not end in "
        "'_coupled' or '_decoupled' -- cannot determine claimed state."
    )
    return None


def _prod_channels_complete(failed: list[str]) -> bool:
    """Parse build-lambda.yaml's deploy_channels.prod_functions for
    governed_channel + break_glass_only completeness.

    The prod class's channel_class ("decoupled_build_pipeline") does not use the ducklake
    class's _decoupled/_coupled suffix convention, so there is no channel_class-vs-actual
    coupling comparison to make for it (unlike _doc_state_from_channel_class above) -- this
    checks field COMPLETENESS instead: both governed_channel and break_glass_only must be
    populated for each prod-class deploy_channels entry. Returns True iff every entry is
    complete; appends a failure (and returns False) for each incomplete entry.
    """
    path = _common.ROOT / "docs" / "contracts" / "build-lambda.yaml"
    data = _load_mapping(failed, path)
    if data is None:
        return False

    complete = True
    for key in _PROD_CHANNEL_KEYS:
        entry = _section(data, "deploy_channels", key)
        if not entry.get("governed_channel") or not entry.get("break_glass_only"):
            failed.append(
                f"Deploy-channel conformance: {path} deploy_channels.{key} missing governed_channel and/or break_glass_only."
            )
            complete = False
    return complete


def _taxonomy_state(
    failed: list[str],
    class_key: str = "ducklake_class",
    label: str = "ducklake",
) -> bool | None:
    """Read docs/contracts/environment-taxonomy.yaml's typed conformance.<class_key> field.

    Generalised (T2.43) via class_key + label so the same typed-field read serves both the
    ducklake class (default args, unchanged behaviour) and the prod class
    (class_key="prod_class", label="prod"). A MISSING key fails loudly rather than defaulting --
    a typed read that silently defaults on a missing key is exactly the silent-pass shape this
    check must not introduce (CFG-11 conversion)."""
    path = _common.ROOT / "docs" / "contracts" / "environment-taxonomy.yaml"
    data = _load_mapping(failed, path)
    if data is None:
        return None

    conformance = data.get("conformance")
    if not isinstance(conformance, dict) or class_key not in conformance:
        failed.append(
            f"Deploy-channel conformance: {path} missing conformance.{class_key} -- cannot determine "
            f"claimed {label} conformance state."
        )
        return None

    value = conformance.get(class_key)
    if value == "DECOUPLED":
        return True
    if value == "COUPLED":
        return False
    failed.append(
        f"Deploy-channel conformance: {path} conformance.{class_key} value {value!r} is neither "
        "'DECOUPLED' nor 'COUPLED' -- ambiguous conformance status."
    )
    return None


def _check_runtime_copies(failed: list[str], contract: dict) -> None:
    """Every Terraform runtime / compatible_runtimes value is a literal equal to lambda_runtime."""
    runtime = contract.get("lambda_runtime")
    if not isinstance(runtime, str) or not _RUNTIME_LITERAL_RE.match(runtime):
        failed.append(f"Deploy-channel conformance: build-lambda.yaml lambda_runtime {runtime!r} is missing or malformed.")
        return
    tf_root = _common.ROOT / "terraform"
    found = 0
    for path in sorted(tf_root.rglob("*")):
        if ".terraform" in path.parts or not path.is_file():
            continue
        rel = path.relative_to(_common.ROOT).as_posix()
        if path.name.endswith(".tf.json"):
            failed.append(f"Deploy-channel conformance: {rel} is Terraform JSON; the runtime leg cannot parse it.")
            continue
        if path.suffix != ".tf":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            failed.append(f"Deploy-channel conformance: cannot read {path}: {exc}")
            continue
        values = [m.group(1) for m in _RUNTIME_ATTR_RE.finditer(text)]
        for m in _COMPAT_RE.finditer(text):
            values.extend(v.strip() for v in m.group(1).replace("[", ",").replace("]", ",").split(",") if v.strip())
        for raw in values:
            found += 1
            literal = raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == '"' else None
            if literal is None:
                failed.append(
                    f"Deploy-channel conformance: {rel} runtime value {raw!r} is not a literal; expected {runtime!r}."
                )
            elif literal != runtime:
                failed.append(
                    f"Deploy-channel conformance: {rel} runtime {literal!r} differs from lambda_runtime {runtime!r}."
                )
    if found == 0:
        failed.append("Deploy-channel conformance: no Lambda runtime found under terraform/.")


def _tf_names(failed: list[str], class_label: str) -> dict[str, str] | None:
    """{function name: file name} for the class's aws_lambda_function blocks. None when there is nothing to compare: a
    failure was appended here, or the class has no such block, which _actual_decoupled_state reports."""
    files = _class_tokens(failed, class_label)
    if files is None:
        return None
    assigned: dict[str, list[list[Token]]] = {}
    for tokens in files.values():
        for local, values in local_values(tokens).items():
            assigned.setdefault(local, []).extend(values)
    functions = [(name, function) for name, tokens in files.items() for function in lambda_functions(tokens)]
    if not functions:
        return None
    names: dict[str, str] = {}
    for file_name, function in functions:
        value = function.name
        if value is None:
            continue
        raw = "".join(f'"{t.text}"' if t.kind == "str" else t.text for t in value)
        if [t.text for t in value[:2]] == ["local", "."] and len(value) == 3 and len(assigned.get(value[2].text, ())) == 1:
            value = assigned[value[2].text][0]
        name = plain_string(value)
        if name is None:
            failed.append(
                f"Deploy-channel conformance: {class_label} Terraform function_name {raw!r} is unresolved or ambiguous "
                f"({file_name}, resource {function.label})."
            )
            return None
        names[name] = file_name
    return names


def _check_manifest_names(failed: list[str], want: set[str]) -> None:
    manifest = _common.ROOT / "src" / "lambdas" / "data-pipeline" / "manifest.yaml"
    data = _load_mapping(failed, manifest)
    if data is None:
        return
    listed = data.get("functions")
    listed = [str(name) for name in listed] if isinstance(listed, list) else []
    if set(listed) != want:
        failed.append(
            f"Deploy-channel conformance: {manifest} functions {sorted(listed)} differ from prod_functions {sorted(want)}."
        )


def _check_workflow_names(failed: list[str], contract: dict, want: set[str]) -> None:
    channel = _section(contract, "deploy_channels", "prod_functions").get("governed_channel")
    if not channel:
        return  # reported by _prod_channels_complete
    wf_rel = str(channel).split()[0]
    try:
        lines = (_common.ROOT / wf_rel).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        failed.append(f"Deploy-channel conformance: prod workflow {wf_rel!r} (governed_channel) is missing or unreadable.")
        return
    fresh = [set(_PROD_NAME_RE.findall(ln)) for ln in lines if _FRESHNESS_MARK in ln]
    if not fresh:
        failed.append(f"Deploy-channel conformance: {wf_rel} has no '{_FRESHNESS_MARK}' line.")
    failed.extend(
        f"Deploy-channel conformance: {wf_rel} freshness names {sorted(names)} differ from prod_functions {sorted(want)}."
        for names in fresh
        if names != want
    )
    failed.extend(
        f"Deploy-channel conformance: {wf_rel} --function-name {arg} is not a literal prod_functions member {sorted(want)}."
        for ln in lines
        for arg in _FUNCTION_NAME_ARG_RE.findall(ln)
        if arg.strip("\"'") not in want
    )


def _check_prod_name_copies(failed: list[str], contract: dict) -> None:
    """prod_functions equals the manifest copy, the workflow copies and the prod Terraform names, less the functions
    declared as awaiting it."""
    targets = _section(contract, "deploy_targets")
    declared, awaiting = targets.get("prod_functions"), targets.get("prod_awaiting_wiring")
    listed = isinstance(declared, list) and declared and all(isinstance(n, str) for n in declared)
    if not listed or not isinstance(awaiting, dict):
        failed.append(
            "Deploy-channel conformance: build-lambda.yaml deploy_targets.prod_functions is not a non-empty list of strings, "
            "or prod_awaiting_wiring is not a mapping ({} when nothing waits)."
        )
        return
    want = set(declared)
    _check_manifest_names(failed, want)
    _check_workflow_names(failed, contract, want)
    tf_names = _tf_names(failed, "prod")
    compared = set(tf_names or {}) - (set(awaiting) - want)
    if tf_names is not None and compared != want:
        stray = "".join(f" {name} is in {tf_names[name]}." for name in sorted(compared - want))
        failed.append(
            f"Deploy-channel conformance: prod Terraform function_names {sorted(compared)} differ from "
            f"prod_functions {sorted(want)}.{stray}"
        )
    _check_awaiting(
        failed, "prod", awaiting, tf_names, ("prod_functions", want), "terraform/personal file outside ducklake*.tf"
    )


def _is_awaiting_entry(entry: object) -> bool:
    if not isinstance(entry, dict) or set(entry) != {"rec", "declared"} or not _REC_ID_RE.match(str(entry["rec"])):
        return False
    if not _DATE_RE.fullmatch(str(entry["declared"])):
        return False
    try:
        date.fromisoformat(str(entry["declared"]))
    except ValueError:
        return False
    return True


def _check_awaiting(
    failed: list[str], label: str, awaiting: dict, names: dict[str, str] | None, listed: tuple[str, set[str]], where: str
) -> None:
    """Every <label>_awaiting_wiring entry holds a rec and a date, is declared in Terraform and is not yet in the deploy
    list. names is _tf_names' answer; listed is the deploy list's key and its function names."""
    key, (listed_key, listed_names) = f"{label}_awaiting_wiring", listed
    declared_in = {name: f" ({file_name})" for name, file_name in (names or {}).items()}
    failed.extend(
        f"Deploy-channel conformance: {key} {name}{declared_in.get(name, '')} must hold exactly rec "
        "(rec-NNNN) and declared (YYYY-MM-DD)."
        for name, entry in awaiting.items()
        if not _is_awaiting_entry(entry)
    )
    if names is None:
        return
    for problem, wrong in (
        (f"in {key} but declared in no {where}", set(awaiting) - set(names)),
        (f"in {listed_key}, so remove it from {key}", listed_names & set(awaiting)),
    ):
        failed.extend(
            f"Deploy-channel conformance: {label} function {name}{declared_in.get(name, '')} is {problem}."
            for name in sorted(wrong)
        )


def _check_ducklake_names(failed: list[str], contract: dict) -> None:
    """The ducklake*.tf function names equal the deploy map's keys plus the functions declared as awaiting it."""
    targets = _section(contract, "deploy_targets")
    mapped, awaiting = targets.get("ducklake_function_zip_keys"), targets.get("ducklake_awaiting_wiring")
    if not isinstance(mapped, dict) or not mapped or not isinstance(awaiting, dict):
        failed.append(
            "Deploy-channel conformance: build-lambda.yaml deploy_targets needs a non-empty ducklake_function_zip_keys "
            "mapping and a ducklake_awaiting_wiring mapping ({} when nothing waits)."
        )
        return
    names = _tf_names(failed, "ducklake")
    _check_awaiting(failed, "ducklake", awaiting, names, ("ducklake_function_zip_keys", set(mapped)), "ducklake*.tf")
    if names is None:
        return
    for problem, wrong in (
        (
            "declared in Terraform but in neither ducklake_function_zip_keys nor ducklake_awaiting_wiring",
            set(names) - {*mapped, *awaiting},
        ),
        ("in ducklake_function_zip_keys but declared in no ducklake*.tf", set(mapped) - set(names)),
    ):
        failed.extend(
            f"Deploy-channel conformance: ducklake function {name}{f' ({names[name]})' if name in names else ''} is {problem}."
            for name in sorted(wrong)
        )


@registry.register("validate_deploy_channel_conformance", owner="platform")
def validate_deploy_channel_conformance(failed: list[str]) -> None:
    """Fail if build-lambda.yaml or environment-taxonomy.yaml disagree with the actual
    terraform/personal ignore_changes=[source_code_hash] state, for EITHER the ducklake class or
    the prod class (T2.43 -- closes the ducklake-only blind spot)."""
    print("\n=== Deploy-channel conformance gate (Decision 125/126) ===")

    pre_count = len(failed)

    # --- ducklake class (original check, unwidened) ---
    actual = _actual_decoupled_state(failed)
    doc_state = _doc_state_from_channel_class(failed)
    taxonomy_state = _taxonomy_state(failed)

    if actual is not None and doc_state is not None and taxonomy_state is not None:
        if doc_state != actual:
            failed.append(
                "Deploy-channel conformance: build-lambda.yaml channel_class claims "
                f"{'decoupled' if doc_state else 'coupled'} but terraform/personal is actually "
                f"{'decoupled' if actual else 'coupled'} -- update deploy_channels.ducklake_functions.channel_class."
            )
        if taxonomy_state != actual:
            failed.append(
                "Deploy-channel conformance: environment-taxonomy.yaml conformance.ducklake_class claims "
                f"{'DECOUPLED' if taxonomy_state else 'COUPLED'} but terraform/personal is actually "
                f"{'decoupled' if actual else 'coupled'} -- update the conformance.ducklake_class field."
            )

    # --- prod class (T2.43 extension) ---
    actual_prod = _actual_decoupled_state(failed, class_label="prod")
    prod_taxonomy_state = _taxonomy_state(failed, class_key="prod_class", label="prod")
    _prod_channels_complete(failed)

    if actual_prod is not None and prod_taxonomy_state is not None and prod_taxonomy_state != actual_prod:
        failed.append(
            "Deploy-channel conformance: environment-taxonomy.yaml conformance.prod_class "
            f"claims {'DECOUPLED' if prod_taxonomy_state else 'COUPLED'} but terraform/personal is "
            f"actually {'decoupled' if actual_prod else 'coupled'} -- update the conformance.prod_class field."
        )

    contract = _load_mapping(failed, _common.ROOT / "docs" / "contracts" / "build-lambda.yaml")
    if contract is not None:
        _check_runtime_copies(failed, contract)
        _check_prod_name_copies(failed, contract)
        _check_ducklake_names(failed, contract)

    registry.examined(5, unit="deploy_channel_classes")
    if len(failed) == pre_count:
        print(
            "  PASS: docs and terraform/personal agree "
            f"(ducklake: {'decoupled' if actual else 'coupled'}; prod: {'decoupled' if actual_prod else 'coupled'})."
        )
