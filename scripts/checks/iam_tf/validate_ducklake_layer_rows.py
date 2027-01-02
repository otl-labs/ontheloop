"""terraform/personal's DuckLake layer rows, engine setting and pins agree (rec-4253, Decision 345)."""

from __future__ import annotations

import re
import subprocess

from scripts.checks import _common, registry

_BLOCK_RE = re.compile(r'^resource "(aws_lambda_layer_version|aws_lambda_function)" "([\w-]+)" \{\n(.*?)^\}', re.S | re.M)
_OPENING_RE = re.compile(r'^\s*resource\s+"?aws_lambda_(?:layer_version|function)"?\s', re.M)
_ENGINE_KEY_RE = re.compile(r"lambda-packages/ducklake-(?:deps|extensions)-([0-9a-z-]+)-[0-9a-f]{8}-layer\.zip")
_PGCLIENT_OBJECT = "lambda-packages/ducklake-pgclient-layer.zip"
_ENGINE_ENV_RE = re.compile(r'^\s*"?DUCKLAKE_ENGINE_VERSION"?\s*=\s*local\.ducklake_engine_version\s*$', re.M)
# A quoted string is kept, so a "//" or "/*" inside one is no comment; a block comment counts only at the start of a line.
_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\\n])*")|(?<!\S)(?:#|//)[^\n]*|^[ \t]*/\*.*?\*/', re.M | re.S)
_KINDS = ("deps", "extensions")


def _attribute(block: str, name: str) -> str | None:
    found = re.search(rf"^\s*{name}\s*=\s*(.+?)\s*$", block, re.M)
    return found.group(1) if found else None


def _blocks(texts: dict[str, str]) -> tuple[str, dict[str, str], dict[str, str]]:
    hcl = "\n".join(_COMMENT_RE.sub(lambda found: found.group(1) or "", text) for text in texts.values())
    rows: dict[str, str] = {}
    functions: dict[str, str] = {}
    for kind, name, body in _BLOCK_RE.findall(hcl):
        (rows if kind == "aws_lambda_layer_version" else functions)[name] = body
    return hcl, rows, functions


def edited_row_problems(base: dict[str, str], head: dict[str, str]) -> list[str]:
    """A published row is never edited, only added or removed: an edit replaces it, or is ignored and publishes nothing."""
    head_rows = _blocks(head)[1]
    return [
        f"layer row {name} is published and was edited: restore it and add a new row beside it"
        for name, body in _blocks(base)[1].items()
        if _attribute(body, "prevent_destroy") == "true" and head_rows.get(name, body) != body
    ]


_LAYER_CHOICES = (
    "local.ducklake_deps_layer_arn",
    "local.ducklake_extensions_layer_arn",
    "aws_lambda_layer_version.ducklake_pgclient.arn",
)


def _base_texts(names: list[str]) -> dict[str, str]:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=_common.ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
        return done.stdout

    base = _common.status_diff_base()
    if base is None:
        raise RuntimeError("no diff base to compare the layer rows with")
    present = git("ls-tree", "--name-only", base, "terraform/personal/").splitlines()
    return {
        name: git("show", f"{base}:terraform/personal/{name}") for name in names if f"terraform/personal/{name}" in present
    }


def _key_problems(name: str, key: str, description: str) -> list[str]:
    built_for = _ENGINE_KEY_RE.fullmatch(key)
    if not built_for:
        known = key == _PGCLIENT_OBJECT
        return [] if known else [f"layer row {name}: s3_key {key} is neither an engine layer's nor the pgclient layer's"]
    engine = built_for.group(1).replace("-", ".")
    named = re.search(rf"(?<![\d.]){re.escape(engine)}(?!\.?\d)", description)
    return [] if named else [f"layer row {name}: description does not name engine {engine} of its s3_key"]


def _row_problems(rows: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    problems: list[str] = []
    keys: dict[str, str] = {}
    for name, body in rows.items():
        if _attribute(body, "prevent_destroy") != "true":
            problems.append(
                f"layer row {name} lacks prevent_destroy = true: an edit would delete a version live functions use"
            )
        ignored = re.search(r"^\s*ignore_changes\s*=\s*\[([^\]]*)\]", body, re.M)
        if not ignored or "source_code_hash" not in ignored.group(1):
            problems.append(f"layer row {name} lacks the ignore_changes = [source_code_hash] marker (Decision 283)")
        for attribute in ("description", "s3_key"):
            if not re.fullmatch(r'"(?:(?!\$\{)[^"])*"', _attribute(body, attribute) or ""):
                problems.append(f"layer row {name}: {attribute} must be a literal, so no other file can replace the row")
        key = (_attribute(body, "s3_key") or "").strip('"')
        if key in keys.values():
            problems.append(f"layer row {name} shares s3_key {key} with another row")
        problems += _key_problems(name, key, _attribute(body, "description") or "")
        keys[name] = key
    return problems, keys


def _selection_problems(
    hcl: str, keys: dict[str, str], wanted_keys: dict[str, str], pinned: str, verified: list[str]
) -> list[str]:
    problems = [
        f"the current {kind} pins have no layer row: add one beside the others with s3_key {key}"
        for kind, key in wanted_keys.items()
        if key not in keys.values()
    ]
    engine = (_attribute(hcl, "ducklake_engine_version") or "").strip('"')
    if engine not in verified:
        problems.append(f"ducklake_engine_version {engine!r} is not in version.yaml's verified_engine_versions {verified}")
    for kind in _KINDS:
        chosen = re.fullmatch(r"aws_lambda_layer_version\.(\w+)\.arn", _attribute(hcl, f"ducklake_{kind}_layer_arn") or "")
        key = keys.get(chosen.group(1), "") if chosen else ""
        if not key.startswith(f"lambda-packages/ducklake-{kind}-{engine.replace('.', '-')}-"):
            problems.append(f"ducklake_{kind}_layer_arn does not name a {kind} layer row of engine {engine}")
        elif engine == pinned and key != wanted_keys[kind]:
            problems.append(f"ducklake_{kind}_layer_arn names an old row: the current pins publish under {wanted_keys[kind]}")
    return problems


def _function_problems(functions: dict[str, str]) -> list[str]:
    problems = []
    for name, body in functions.items():
        listed = re.search(r"^\s*layers\s*=\s*(\[[^\]]*\]|.*)", body, re.M)
        entries = re.sub(r"#.*", "", listed.group(1)).strip("[] \n").split(",") if listed else []
        others = [entry.strip() for entry in entries if entry.strip() and entry.strip() not in _LAYER_CHOICES]
        if others and (name.startswith("ducklake_") or "ducklake" in str(others)):
            problems.append(f"function {name} takes layers {others}: use the ducklake_*_layer_arn locals or the pgclient row")
        engine_layer = re.search(r"local\.ducklake_(deps|extensions)_layer_arn", body)
        if name.startswith("ducklake_") and not engine_layer:
            problems.append(f"function {name} has no engine layer: list a ducklake_*_layer_arn local in its layers")
        if engine_layer and not _ENGINE_ENV_RE.search(body):
            problems.append(
                f"function {name} has an engine layer but does not set DUCKLAKE_ENGINE_VERSION = local.ducklake_engine_version"
            )
    return problems


def layer_row_problems(texts: dict[str, str], *, wanted_keys: dict[str, str], pinned: str, verified: list[str]) -> list[str]:
    """*wanted_keys* maps deps/extensions to the S3 key the current pins publish under; *texts* is {file: HCL}."""
    hcl, rows, functions = _blocks(texts)
    problems, keys = _row_problems(rows)
    if len(_OPENING_RE.findall(hcl)) != len(rows) + len(functions):
        problems.append(
            "a Lambda function or layer block could not be read: open it at the line start and close it with a bare }"
        )
    return problems + _selection_problems(hcl, keys, wanted_keys, pinned, verified) + _function_problems(functions)


def _verified_list(version: dict) -> list[str]:
    verified = version["verified_engine_versions"]
    if not isinstance(verified, list):
        raise ValueError(f"verified_engine_versions must be a list, got {verified!r}")
    return verified


@registry.register("validate_ducklake_layer_rows", owner="platform")
def validate_ducklake_layer_rows(failed: list[str]) -> None:
    """Fail when a layer row could be replaced, the current pins have no row, or a function's layers and engine disagree."""
    print("\n=== DuckLake layer rows and engine setting (Decision 345) ===")
    texts: dict[str, str] = {}
    try:
        import yaml  # noqa: PLC0415

        from ontheloop.paths import role_rel  # noqa: PLC0415
        from scripts.build_lambda_config import ducklake_layer_key  # noqa: PLC0415

        texts = {p.name: p.read_text(encoding="utf-8") for p in sorted((_common.ROOT / "terraform" / "personal").glob("*.tf"))}
        version = yaml.safe_load((_common.ROOT / role_rel("ducklake_version")).read_text(encoding="utf-8"))
        problems = layer_row_problems(
            texts,
            wanted_keys={kind: ducklake_layer_key(f"ducklake-{kind}-layer.zip") for kind in _KINDS},
            pinned=version["duckdb_version"],
            verified=_verified_list(version),
        ) + edited_row_problems(
            _base_texts([name for name, text in texts.items() if "aws_lambda_layer_version" in text]), texts
        )
    except Exception as exc:  # noqa: BLE001 -- an unreadable input is a failure, never a pass
        problems = [f"could not be read: {exc!r}"]
    registry.examined(len(texts), unit="terraform_files")
    failed.extend(f"ducklake-layer-rows: {problem}" for problem in problems)
    print("\n".join(f"  FAIL: {problem}" for problem in problems) or "  PASS")
