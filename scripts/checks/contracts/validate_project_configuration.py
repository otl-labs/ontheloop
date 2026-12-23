"""Project-configuration registry check (Decision 224): schema and cross-reference rules for
docs/contracts/project-configuration.yaml, and (rec-5908) the role-table rules for docs/contracts/path-roles.yaml
through scripts/checks/contracts/_path_roles.py.

The contract is the sole registry of user-set configuration: one row per setting with its kind,
home per substrate, readers, setter, override and exported variables, local and cloud defaults,
and this repository's current home and migration status. Rules enforced here:

(a) row ids are unique; (b) kind is a key of kinds; (c) every home named in a row is a key of
homes and allowed for the row's kind on that substrate by kind_homes, and a secret or private row
(or kind_homes.secret/private on any substrate) never names a tracked or in-tree home
(project_file, clone_file); a row naming vendor_store, container_env_file or fargate_injection
cites Decision 206 clause 2 in its basis; (d) applies_when is "always", {port, adapter} declared
in docs/contracts/ports.yaml, or {cloud} in clouds, and an id segment <port> is allowed only on an
applies_when: always row; (e) secret/private rows carry a non-null variable and null defaults;
project/machine rows carry a null variable or one matching ^OTL_[A-Z0-9_]+$; exports match
^[A-Z][A-Z0-9_]*$; (f) every reader is an existing repository path or an owning item that
resolves; (g) this_repository shape, status and current_home/home consistency; (h) enforcement is
"advisory" or a registered check name; (i) every semantics key names a row field or a top-level
key; (j) ambient_trigger exists and names this contract; (k) a row id fits its applies_when; (l) the
gates.<persona>.verdict_source row ids name exactly the kind-verdict personas of
docs/contracts/executor-personas.yaml, one row each, each kind project with a null variable and equal local and
cloud defaults in {in_session, actions}; and a project_file home carrying a gates key while a gates row's
this_repository.current_home is null is a finding (no reader reads it yet), as is one that does not parse;
(m) exactly one gates.verdict_app.app_id row and exactly one gates.agent_user.id row, each kind project with a null
variable, defaults.local equal to defaults.cloud, each null or a positive integer (never a bool); (n) the files key,
as tests/checks/contracts/
test__manifest.py names it; (o) a project or machine row whose homes name project_file or clone_file carries a type
(string, integer, boolean, list, mapping or a strict {enum}) and any other row carries none, and a list or mapping row
carries no variable; (p) every non-null default of a typed row is a value of its type, decided by
scripts.settings.schema.value_matches; (q) layers, when present, is {use, by}: use a non-empty proper subsequence of
precedence.project_and_machine in order, including every file layer the row's homes name, only on a project or machine
row, and by a non-empty list of otl clause ids matching decision-entry.yaml id_grammar.pattern (read from the check
root, fail closed) whose Decision exists and is not 224, since only another Decision narrows cl.3's precedence
(Decision 276 cl.7; the match moves onto the shared id parser with rec-5823, Decision 294 cl.7; the check proves the
Decision exists, not that it authorises the narrowing, which scout and critique judge); (r) the settings file at
files.project_file validates with scripts.settings.schema (a parse error or non-mapping top level is one finding),
each ports.<id> names a port of ports.yaml and each ports.<id>.adapter one of its adapters; a missing file is no
finding here (the path resolver's marker guards it) and files.local_root is never read.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from scripts.checks import registry
from scripts.checks.contracts._path_roles import check_path_roles
from scripts.checks.contracts.validate_ports_contract import _dec_numbers, _resolves, _roadmap_criteria
from scripts.paths import contract_rel, current
from scripts.settings.schema import parse_text, schema_from_contract, validate_document, value_matches

_CONTRACT_BASENAME = "project-configuration.yaml"
_CHECK_LABEL = "Project configuration contract"
_TRACKED_OR_IN_TREE_HOMES = frozenset({"project_file", "clone_file"})
_D206_HOMES = frozenset({"vendor_store", "container_env_file", "fargate_injection"})
_OTL_VARIABLE = r"^OTL_[A-Z0-9_]+$"
_EXPORT_VARIABLE = r"^[A-Z][A-Z0-9_]*$"
_PORT_ADAPTER_ID = re.compile(r"^ports\.([a-z0-9_]+)\.([a-z0-9_]+)\.")
_CLOUD_ID = re.compile(r"^clouds\.([a-z0-9_]+)\.")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ThisRepository(_Strict):
    current_home: str | None
    note: str | None = None
    status: Literal["open", "resolved", "accepted"]
    owning_item: str

    @model_validator(mode="after")
    def _shape(self) -> "ThisRepository":
        if self.current_home is None and not (self.note and self.note.strip()):
            raise ValueError("current_home null needs a non-empty note")
        if self.status == "accepted" and not re.match(r"^dec-\d+$", self.owning_item):
            raise ValueError("accepted status needs a dec-NNN owning_item")
        return self


class Files(_Strict):
    project_file: str
    local_root: str
    retired: list[str]


class Defaults(_Strict):
    local: Any
    cloud: Any


_ROW_TYPES = ("string", "integer", "boolean", "list", "mapping")


class EnumType(_Strict):
    enum: list[str]

    @model_validator(mode="after")
    def _shape(self) -> "EnumType":
        if not self.enum or len(set(self.enum)) != len(self.enum):
            raise ValueError("enum needs a non-empty list of unique strings")
        return self


class Layers(_Strict):
    use: list[str]
    by: list[str]


class SettingsFileSpec(_Strict):
    version_key: str
    versions: list[int]
    clone_file_unknown_keys: Literal["warn", "error"]

    @model_validator(mode="after")
    def _shape(self) -> "SettingsFileSpec":
        if not self.versions or any(isinstance(v, bool) or v < 1 for v in self.versions):
            raise ValueError("versions needs a non-empty list of positive integers")
        return self


class Setting(_Strict):
    id: str
    kind: str
    type: str | EnumType | None = None
    layers: Layers | None = None
    basis: str
    applies_when: dict[str, str] | Literal["always"]
    homes: dict[str, Any]
    variable: str | None
    exports: list[str]
    readers: list[str]
    set_by: Literal["init", "user"]
    defaults: Defaults
    this_repository: ThisRepository | None
    enforcement: str

    @model_validator(mode="after")
    def _shape(self) -> "Setting":
        if not self.basis.strip():
            raise ValueError(f"setting {self.id}: basis is blank")
        if isinstance(self.type, str) and self.type not in _ROW_TYPES:
            raise ValueError(f"setting {self.id}: type {self.type!r} is not one of {_ROW_TYPES} or an enum")
        return self


class ProjectConfigurationBody(_Strict):
    contract: dict[str, Any]
    amendment_log: list[Any]
    ambient_trigger: str
    kinds: dict[str, str]
    homes: dict[str, str]
    kind_homes: dict[str, dict[str, list[str]]]
    precedence: dict[str, list[str]]
    clouds: list[str]
    files: Files
    settings_file: SettingsFileSpec
    not_configuration: dict[str, str]
    semantics: dict[str, str]
    settings: list[Setting]

    @model_validator(mode="after")
    def _unique(self) -> "ProjectConfigurationBody":
        ids = [s.id for s in self.settings]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate setting ids")
        return self


def _homes_for(body: ProjectConfigurationBody, row: Setting, substrate: str) -> list[str]:
    value = row.homes.get(substrate)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _check_homes(body: ProjectConfigurationBody) -> list[str]:
    findings: list[str] = []
    for kind, substrates in body.kind_homes.items():
        for substrate, names in substrates.items():
            for name in names:
                if name not in body.homes:
                    findings.append(f"kind_homes.{kind}.{substrate} names undeclared home {name!r}")
                if kind in ("secret", "private") and name in _TRACKED_OR_IN_TREE_HOMES:
                    findings.append(f"kind_homes.{kind}.{substrate} names tracked/in-tree home {name!r}")
    for row in body.settings:
        if row.kind not in body.kinds:
            findings.append(f"setting {row.id}: kind {row.kind!r} is not a key of kinds")
            continue
        allowed = body.kind_homes.get(row.kind, {})
        for substrate in ("local", "ci", "cloud"):
            for name in _homes_for(body, row, substrate):
                if name not in body.homes:
                    findings.append(f"setting {row.id}: home {name!r} ({substrate}) is not a declared home")
                    continue
                if name not in allowed.get(substrate, []):
                    findings.append(f"setting {row.id}: home {name!r} is not allowed for kind {row.kind!r} on {substrate}")
                if row.kind in ("secret", "private") and name in _TRACKED_OR_IN_TREE_HOMES:
                    findings.append(f"setting {row.id}: secret/private row names tracked/in-tree home {name!r}")
                if name in _D206_HOMES and "Decision 206 clause 2" not in row.basis:
                    findings.append(f"setting {row.id}: home {name!r} needs 'Decision 206 clause 2' cited in basis")
    return findings


def _check_applies_when(body: ProjectConfigurationBody, ports: dict[str, set[str]]) -> list[str]:
    findings: list[str] = []
    for row in body.settings:
        aw = row.applies_when
        port_match = _PORT_ADAPTER_ID.match(row.id)
        cloud_match = _CLOUD_ID.match(row.id)
        if aw == "always":
            if port_match:
                findings.append(f"setting {row.id}: a ports.<port>.<adapter>.* id needs applies_when port/adapter, not always")
            continue
        if set(aw) == {"port", "adapter"}:
            if aw["adapter"] not in ports.get(aw["port"], set()):
                findings.append(f"setting {row.id}: applies_when {aw} does not name a declared port/adapter pair")
            if port_match and (port_match.group(1), port_match.group(2)) != (aw["port"], aw["adapter"]):
                findings.append(f"setting {row.id}: id does not match its applies_when port/adapter")
        elif set(aw) == {"cloud"}:
            if aw["cloud"] not in body.clouds:
                findings.append(f"setting {row.id}: applies_when cloud {aw['cloud']!r} is not declared")
            if cloud_match and cloud_match.group(1) != aw["cloud"]:
                findings.append(f"setting {row.id}: id does not match its applies_when cloud")
        else:
            findings.append(f"setting {row.id}: applies_when {aw} is neither always, {{port, adapter}} nor {{cloud}}")
    return findings


def _check_variables(body: ProjectConfigurationBody) -> list[str]:
    findings: list[str] = []
    for row in body.settings:
        if row.kind in ("secret", "private"):
            if not row.variable:
                findings.append(f"setting {row.id}: secret/private row needs a non-null variable")
            if row.defaults.local is not None or row.defaults.cloud is not None:
                findings.append(f"setting {row.id}: secret/private row needs null defaults")
        else:
            if row.variable is not None and not re.match(_OTL_VARIABLE, row.variable):
                findings.append(f"setting {row.id}: variable {row.variable!r} does not match {_OTL_VARIABLE}")
        for export in row.exports:
            if not re.match(_EXPORT_VARIABLE, export):
                findings.append(f"setting {row.id}: export {export!r} does not match {_EXPORT_VARIABLE}")
    return findings


def _check_readers(body: ProjectConfigurationBody, root: Path, items: dict[str, set[str]], decs: set[int]) -> list[str]:
    findings: list[str] = []
    for row in body.settings:
        for reader in row.readers:
            if (root / reader).exists():
                continue
            if _resolves(reader, items, decs):
                continue
            findings.append(f"setting {row.id}: reader {reader!r} is neither an existing path nor a resolvable owning item")
    return findings


def _check_this_repository(
    body: ProjectConfigurationBody, root: Path, items: dict[str, set[str]], decs: set[int]
) -> list[str]:
    findings: list[str] = []
    files = body.files
    local_home_path = {"project_file": files.project_file, "clone_file": files.local_root + "config.yaml"}
    for row in body.settings:
        tr = row.this_repository
        if tr is None:
            continue
        if not _resolves(tr.owning_item, items, decs):
            findings.append(f"setting {row.id}: this_repository.owning_item {tr.owning_item!r} does not resolve")
        if tr.status == "resolved":
            local_homes = _homes_for(body, row, "local")
            expected = local_home_path.get(local_homes[0]) if local_homes else None
            if row.kind in ("secret", "private"):
                if tr.current_home is not None:
                    findings.append(f"setting {row.id}: resolved secret/private row needs a null current_home")
            elif expected is not None and tr.current_home != expected:
                findings.append(f"setting {row.id}: resolved row's current_home does not match its local home {expected!r}")
            if expected == files.project_file and not (root / expected).exists():
                findings.append(f"setting {row.id}: resolved row names {expected!r}, which does not exist")
    return findings


def _path_finding(field: str, path: str, *, folder: bool) -> str | None:
    if folder != path.endswith("/"):
        return f"{field} {path!r} must {'end' if folder else 'not end'} with '/'"
    body = path.removesuffix("/")
    pure = PurePosixPath(body)
    if not body or body == "." or "\\" in body or pure.is_absolute() or str(pure) != body or ".." in pure.parts:
        return f"{field} {path!r} must be a normalised relative path (no leading '/', './', '..', '//' or backslash)"
    return None


def _check_files(body: ProjectConfigurationBody, root: Path) -> list[str]:
    files = body.files
    project = _path_finding("files.project_file", files.project_file, folder=False)
    local = _path_finding("files.local_root", files.local_root, folder=True)
    out = [f for f in (project, local) if f]
    if project is None and not files.project_file.endswith(".yaml"):
        out.append(f"files.project_file {files.project_file!r} must be a .yaml file")
    if project is None and local is None and files.project_file.startswith(files.local_root):
        out.append(f"files.project_file {files.project_file!r} sits under files.local_root, which is never tracked")
    for retired in files.retired:
        if bad := _path_finding("files.retired entry", retired, folder=False):
            out.append(bad)
        elif retired.casefold() == files.project_file.casefold() or (
            local is None and retired.casefold().startswith(files.local_root.casefold())
        ):
            out.append(f"files.retired entry {retired!r} names the settings file or per-clone state, never a retired file")
        elif (root / retired).is_file():
            out.append(f"{retired} is retired and must not exist; the settings file is {files.project_file}")
    return out


def _check_enforcement(body: ProjectConfigurationBody) -> list[str]:
    checks = registry.all_checks()
    return [
        f"setting {row.id}: enforcement {row.enforcement!r} is neither 'advisory' nor a registered check"
        for row in body.settings
        if row.enforcement != "advisory" and row.enforcement not in checks
    ]


def _check_semantics(body: ProjectConfigurationBody) -> list[str]:
    top_level = set(ProjectConfigurationBody.model_fields)
    row_fields = set(Setting.model_fields)
    return [f"semantics key {k!r} names no field" for k in body.semantics if k not in top_level and k not in row_fields]


def _check_trigger(body: ProjectConfigurationBody, root: Path) -> list[str]:
    path = root / body.ambient_trigger
    target = f"docs/contracts/{_CONTRACT_BASENAME}"
    if not path.is_file() or target not in path.read_text(encoding="utf-8"):
        return [f"ambient_trigger {body.ambient_trigger!r} does not exist or no longer names {target}"]
    return []


def _ports_map(root: Path) -> dict[str, set[str]]:
    data = yaml.safe_load((root / contract_rel("ports.yaml")).read_text(encoding="utf-8"))
    return {p["id"]: {a["id"] for a in p["adapters"]} for p in data["ports"]}


_GATE_ID = re.compile(r"^gates\.([A-Za-z0-9_]+)\.verdict_source$")
_GATE_VALUES = ("in_session", "actions")


def _verdict_personas(root: Path) -> set[str]:
    data = yaml.safe_load((root / contract_rel("executor-personas.yaml")).read_text(encoding="utf-8"))
    return {p["persona"] for p in data["personas"] if p.get("kind") == "verdict"}


def _check_gate_rows(body: ProjectConfigurationBody, root: Path) -> list[str]:
    rows: dict[str, list[Setting]] = {}
    for row in body.settings:
        match = _GATE_ID.match(row.id)
        if match:
            rows.setdefault(match.group(1), []).append(row)
    try:
        personas = _verdict_personas(root)
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        return [f"docs/contracts/executor-personas.yaml cannot be read for rule (l): {exc}"]
    out = [f"gates.{p}.verdict_source row is missing for verdict persona {p}" for p in sorted(personas - rows.keys())]
    out += [f"gates.{p}.verdict_source names {p}, which is not a verdict persona" for p in sorted(rows.keys() - personas)]
    for persona, group in sorted(rows.items()):
        for row in group:
            if row.kind != "project" or row.variable is not None:
                out.append(f"setting {row.id}: must be kind project with a null variable")
            local, cloud = row.defaults.local, row.defaults.cloud
            if local not in _GATE_VALUES or cloud not in _GATE_VALUES:
                out.append(f"setting {row.id}: defaults must each be in_session or actions")
            elif local != cloud:
                out.append(f"setting {row.id}: defaults.local and defaults.cloud must be equal")
    unread = [r for g in rows.values() for r in g if r.this_repository and r.this_repository.current_home is None]
    rel = body.files.project_file
    if (root / rel).is_file():
        try:
            parsed = yaml.safe_load((root / rel).read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            out.append(f"{rel} does not parse ({exc}); a gates key there would go unread")
        else:
            if unread and isinstance(parsed, dict) and "gates" in parsed:
                out.append(f"{rel} sets a gate no reader reads (T4.40 c33 moves the reader first)")
    return out


_ID_ROWS = ("gates.verdict_app.app_id", "gates.agent_user.id")


def _check_id_rows(body: ProjectConfigurationBody) -> list[str]:
    out: list[str] = []
    for row_id in _ID_ROWS:
        rows = [r for r in body.settings if r.id == row_id]
        if len(rows) != 1:
            out.append(f"{row_id} row is missing" if not rows else f"{row_id} must be exactly one row")
        for row in rows:
            if row.kind != "project" or row.variable is not None:
                out.append(f"setting {row.id}: must be kind project with a null variable")
            local, cloud = row.defaults.local, row.defaults.cloud
            if local != cloud or type(local) is not type(cloud):
                out.append(f"setting {row.id}: defaults.local and defaults.cloud must be equal")
            elif local is not None and (isinstance(local, bool) or not isinstance(local, int) or local <= 0):
                out.append(f"setting {row.id}: defaults must each be null or a positive integer")
    return out


def _file_homes(body: ProjectConfigurationBody, row: Setting) -> set[str]:
    return {h for s in ("local", "ci", "cloud") for h in _homes_for(body, row, s)} & _TRACKED_OR_IN_TREE_HOMES


def _row_type(row: Setting) -> Any:
    return row.type.model_dump() if isinstance(row.type, EnumType) else row.type


def _check_types(body: ProjectConfigurationBody) -> list[str]:
    out: list[str] = []
    for row in body.settings:
        typed = row.kind in ("project", "machine") and bool(_file_homes(body, row))
        if typed and row.type is None:
            out.append(f"setting {row.id}: a project or machine row with a file home needs a type")
        if not typed and row.type is not None:
            out.append(f"setting {row.id}: carries a type but is not a project or machine row with a file home")
        if typed and row.type in ("list", "mapping") and row.variable is not None:
            out.append(f"setting {row.id}: a {row.type} row takes no variable; the loader reads no env value for it")
    return out


def _check_defaults(body: ProjectConfigurationBody) -> list[str]:
    return [
        f"setting {row.id}: defaults.{where} is not a value of the row's type"
        for row in body.settings
        if row.type is not None
        for where, value in (("local", row.defaults.local), ("cloud", row.defaults.cloud))
        if value is not None and not value_matches(_row_type(row), value)
    ]


def _id_pattern(contracts: Path) -> tuple[re.Pattern[str] | None, str | None]:
    try:
        data = yaml.safe_load((contracts / "decision-entry.yaml").read_text(encoding="utf-8"))
        return re.compile(data["id_grammar"]["pattern"]), None
    except (OSError, yaml.YAMLError, KeyError, TypeError, re.error) as exc:
        return None, f"decision-entry.yaml id_grammar.pattern cannot be used for rule (q): {type(exc).__name__}"


def _by_finding(row_id: str, ref: str, pattern: re.Pattern[str], decs: set[int]) -> str | None:
    match = pattern.match(ref)
    prefix = f"setting {row_id}: layers.by entry {ref!r}"
    if match is None:
        return f"{prefix} does not match id_grammar.pattern"
    if match.group("issuer") != "otl" or match.group("clause") is None:
        return f"{prefix} must be an otl clause id (otl-NNN#cN)"
    number = int(match.group("number"))
    if number == 224:
        return f"{prefix} cites Decision 224, which sets the precedence; another Decision must narrow it"
    return None if number in decs else f"{prefix} names no existing Decision"


def _check_layers(body: ProjectConfigurationBody, contracts: Path, decs: set[int]) -> list[str]:
    rows = [r for r in body.settings if r.layers is not None]
    if not rows:
        return []
    pattern, problem = _id_pattern(contracts)
    out = [problem] if problem else []
    prec = body.precedence["project_and_machine"]
    for row in rows:
        layers = row.layers
        assert layers is not None
        head = f"setting {row.id}: layers"
        if row.kind not in ("project", "machine"):
            out.append(f"{head} apply only to a project or machine row")
        idx = [prec.index(u) for u in layers.use if u in prec]
        if not layers.use or len(idx) != len(layers.use) or idx != sorted(set(idx)) or len(layers.use) >= len(prec):
            out.append(f"{head}.use must be a non-empty proper subsequence of precedence.project_and_machine, in order")
        if omitted := sorted(_file_homes(body, row) - set(layers.use)):
            out.append(f"{head}.use omits {omitted}, a file home the row names")
        if not layers.by:
            out.append(f"{head}.by must be a non-empty list of otl clause ids")
        out += [f for ref in layers.by if pattern and (f := _by_finding(row.id, ref, pattern, decs))]
    return out


def _check_settings_file(body: ProjectConfigurationBody, root: Path) -> list[str]:
    rel = body.files.project_file
    path = root / rel
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"{rel}: cannot be read ({type(exc).__name__})"]
    data, parse_findings = parse_text(text, rel)
    if parse_findings:
        return parse_findings
    findings, _ = validate_document(data, "project_file", schema_from_contract(body.model_dump()))
    out = [f"{rel}: {f}" for f in findings]
    ports = _ports_map(root)
    declared = data.get("ports") if isinstance(data, dict) else None
    for pid, value in declared.items() if isinstance(declared, dict) else ():
        if pid not in ports:
            out.append(f"{rel}: ports.{pid} is not a port of docs/contracts/ports.yaml")
        elif isinstance(value, dict) and isinstance(value.get("adapter"), str) and value["adapter"] not in ports[pid]:
            out.append(f"{rel}: ports.{pid}.adapter is not an adapter of port {pid}")
    return out


def _rule_findings(body: ProjectConfigurationBody, root: Path, contracts: Path) -> list[str]:
    items, decs = _roadmap_criteria(root), _dec_numbers(root)
    return [
        *_check_homes(body),
        *_check_applies_when(body, _ports_map(root)),
        *_check_variables(body),
        *_check_readers(body, root, items, decs),
        *_check_this_repository(body, root, items, decs),
        *_check_enforcement(body),
        *_check_semantics(body),
        *_check_trigger(body, root),
        *_check_gate_rows(body, root),
        *_check_id_rows(body),
        *_check_files(body, root),
        *_check_types(body),
        *_check_defaults(body),
        *_check_layers(body, contracts, decs),
        *_check_settings_file(body, root),
        *check_path_roles(root),
    ]


@registry.register("validate_project_configuration", owner="platform")
def validate_project_configuration(failed: list[str], root: Path | None = None) -> None:
    """Fail if docs/contracts/project-configuration.yaml violates its schema or any cross-reference rule."""
    print("\n=== Project configuration contract (project-configuration.yaml) ===")
    base = root if root is not None else current().project_root
    path = base / contract_rel(_CONTRACT_BASENAME)
    try:
        body = ProjectConfigurationBody.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        findings = _rule_findings(body, base, path.parent)
    except (OSError, yaml.YAMLError, ValidationError, KeyError, TypeError, ValueError) as exc:
        failed.append(_CHECK_LABEL)
        print(f"  FAIL: {path}: {exc}")
        registry.skipped(f"{_CONTRACT_BASENAME} not loadable")
        return
    if findings:
        failed.append(_CHECK_LABEL)
        for finding in findings:
            print(f"  FAIL: {finding}")
    else:
        print(f"  PASS: {_CONTRACT_BASENAME} satisfies every rule ({len(body.settings)} settings).")
    registry.examined(len(body.settings), unit="settings")
