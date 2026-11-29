"""Pure derivation of the --pre pre-commit target (rec-5768, Decision 235 cl.1 narrowing).

A diff that changes a detect-secrets baseline no longer forces every hook over every tracked file: the
target is the diff plus every file whose baseline entries changed. Anything that could change a file's
secret-scan outcome by other means (the pre-commit config, a baseline setting, an out-of-band detector
input, any read or parse failure) still derives mode "all". Contract:
docs/contracts/presubmit-tool-pin-escalation.yaml.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

import yaml

from scripts.checks import _common

_PRECOMMIT_CONFIG_PATH = ".pre-commit-config.yaml"
BASELINE_PER_FILE_KEY = "results"
BASELINE_IGNORED_KEYS = frozenset({"generated_at"})
_OUT_OF_BAND_ENTRY_KEYS = frozenset({"file_hash", "file_name", "model"})


@dataclass(frozen=True)
class PrecommitScope:
    mode: str
    files: tuple[str, ...]
    reason: str
    entries_changed: int = 0


def _precommit_global_inputs(base_ref: str) -> frozenset[str] | None:
    """Return the derived global-input set: the pre-commit config's own path, plus every path a hook's
    `--baseline` arg names (today: `.secrets.baseline`, via detect-secrets). Read at `base_ref` -- never
    HEAD or the working tree -- so a PR cannot weaken its own trigger by editing the config it is
    escalated on (docs/contracts/presubmit-tool-pin-escalation.yaml).

    Returns None on any read or parse failure -- the caller must treat None as FAIL CLOSED (dec-55).
    """
    result = _common.run(
        ["git", "show", f"{base_ref}:{_PRECOMMIT_CONFIG_PATH}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=_common.ROOT,
    )
    if result.returncode != 0:
        return None
    try:
        data = yaml.safe_load(result.stdout)
    except yaml.YAMLError:
        return None
    if not isinstance(data, dict):
        return None
    inputs = {_PRECOMMIT_CONFIG_PATH}
    for repo in data.get("repos") or []:
        for hook in (repo or {}).get("hooks") or []:
            args = (hook or {}).get("args") or []
            for i, arg in enumerate(args):
                if arg == "--baseline" and i + 1 < len(args):
                    inputs.add(str(args[i + 1]))
    return frozenset(inputs)


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _settings_out_of_band(side: dict[str, Any]) -> bool:
    """True when a plugins_used or filters_used entry names an input outside the baseline JSON, or is malformed."""
    for key in ("plugins_used", "filters_used"):
        entries = side.get(key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            return True
        for entry in entries:
            if not isinstance(entry, dict):
                return True
            if _OUT_OF_BAND_ENTRY_KEYS & entry.keys():
                return True
            path = entry.get("path")
            if path is not None and not isinstance(path, str):
                return True
            if key == "plugins_used" and "path" in entry:
                return True
            if key == "filters_used" and isinstance(path, str) and path.startswith("file://"):
                return True
    return False


def _read_base_baseline(path: str, base_ref: str) -> Any:
    result = _common.run(
        ["git", "show", f"{base_ref}:{path}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=_common.ROOT,
    )
    if result.returncode != 0:
        return None
    return _loads(result.stdout)


def _read_head_baseline(path: str) -> Any:
    try:
        text = (_common.ROOT / path).read_text(encoding="utf-8")
    except OSError:
        return None
    return _loads(text)


def _loads(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _entry_extras(base: dict[str, Any], head: dict[str, Any]) -> set[str] | None:
    """Filenames whose entries differ between base and head results; None when the shape is malformed."""
    base_results = base.get(BASELINE_PER_FILE_KEY)
    head_results = head.get(BASELINE_PER_FILE_KEY)
    if not isinstance(base_results, dict) or not isinstance(head_results, dict):
        return None
    extras: set[str] = set()
    for name in base_results.keys() | head_results.keys():
        sides = []
        for results in (base_results, head_results):
            entries = results.get(name, [])
            if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                return None
            sides.append(sorted(_canon(e) for e in entries))
        if name not in base_results or name not in head_results or sides[0] != sides[1]:
            extras.add(name)
    return extras


def _is_safe_relative(name: str) -> bool:
    if not name or name.startswith("/"):
        return False
    parts = PurePosixPath(name).parts
    return ".." not in parts and PurePosixPath(name).as_posix() == name


def _all(reason: str, files: list[str]) -> PrecommitScope:
    return PrecommitScope("all", tuple(files), reason)


def derive_scope(files: list[str], base_ref: str) -> PrecommitScope:
    global_inputs = _precommit_global_inputs(base_ref)
    if global_inputs is None:
        return _all("pre-commit config unreadable at base ref (fail closed)", files)
    if not set(files) & global_inputs:
        return PrecommitScope("changed", tuple(files), "diff touches no pre-commit global input")
    if _PRECOMMIT_CONFIG_PATH in files:
        return _all("pre-commit config changed", files)

    extras: set[str] = set()
    for path in sorted(set(files) & global_inputs):
        base = _read_base_baseline(path, base_ref)
        head = _read_head_baseline(path)
        if not isinstance(base, dict) or not isinstance(head, dict):
            return _all(f"{path}: unreadable or malformed baseline (fail closed)", files)
        for key in (base.keys() | head.keys()) - {BASELINE_PER_FILE_KEY} - BASELINE_IGNORED_KEYS:
            if key not in base or key not in head or _canon(base[key]) != _canon(head[key]):
                return _all(f"{path}: baseline setting {key!r} changed", files)
        if _settings_out_of_band(base) or _settings_out_of_band(head):
            return _all(f"{path}: out-of-band detector input", files)
        changed = _entry_extras(base, head)
        if changed is None:
            return _all(f"{path}: malformed results (fail closed)", files)
        extras |= changed

    target = list(files)
    for name in sorted(extras):
        if name not in target and _is_safe_relative(name) and (_common.ROOT / name).is_file():
            target.append(name)
    return PrecommitScope("targeted", tuple(target), "baseline entries changed", len(extras))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Derive the --pre pre-commit target.")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args(argv)
    scope = derive_scope(list(args.paths), args.base)
    extra = len([f for f in scope.files if f not in set(args.paths)])
    print(f"mode={scope.mode} extra={extra}")
    for name in scope.files:
        print(name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
