"""Readers behind the prompt compliance checks.

Parses the ``## Behavioural Invariants`` block of a skill file, where each key is a rule and its value names what
enforces it, and reads docs/contracts/instruction-architecture.yaml for the block's sources and the layer locations.
validate_prompt_compliance and validate_instruction_architecture_layers judge what these return.
"""

import re
from pathlib import Path

try:
    import yaml
except ImportError:

    class yaml:  # type: ignore[no-redef]
        """Sentinel: pyyaml not installed."""

        @staticmethod
        def safe_load(stream: str) -> dict:
            raise ImportError("pyyaml is required: pip install pyyaml")


ROOT = Path(__file__).resolve().parent.parent

_INVARIANTS_PATTERN = re.compile(
    r"##\s+Behavioural Invariants\s*\n+```ya?ml\n(.*?)```",
    re.DOTALL,
)

_INSTRUCTION_ARCH_PATH = ROOT / "docs" / "contracts" / "instruction-architecture.yaml"
_INSTRUCTION_ARCH_REGISTRY: dict | None = None


def _load_instruction_architecture() -> dict:
    """Load and cache the instruction-architecture.yaml contract.

    No I/O at module import time.
    On any failure (absent file, parse error, yaml unavailable) returns a
    fallback dict with behavioural_invariant_sources=['.claude/skills/*/SKILL.md']
    and empty layers.
    """
    global _INSTRUCTION_ARCH_REGISTRY
    if _INSTRUCTION_ARCH_REGISTRY is not None:
        return _INSTRUCTION_ARCH_REGISTRY

    _fallback: dict = {"behavioural_invariant_sources": [".claude/skills/*/SKILL.md"], "layers": []}

    try:
        raw = _INSTRUCTION_ARCH_PATH.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
        if not isinstance(data, dict):
            _INSTRUCTION_ARCH_REGISTRY = _fallback
            return _fallback
        _INSTRUCTION_ARCH_REGISTRY = data
        return data
    except Exception:
        _INSTRUCTION_ARCH_REGISTRY = _fallback
        return _fallback


def get_behavioural_invariant_sources() -> list[str]:
    """Return the list of glob patterns for files that carry Behavioural Invariants blocks.

    Reads behavioural_invariant_sources from instruction-architecture.yaml.
    Falls back to ['.claude/skills/*/SKILL.md'] if the YAML is absent or unparseable.
    """
    contract = _load_instruction_architecture()
    sources = contract.get("behavioural_invariant_sources")
    if isinstance(sources, list) and sources:
        return [str(s) for s in sources]
    return [".claude/skills/*/SKILL.md"]


def check_layer_compliance(contract: dict) -> list[str]:
    r"""Check that every layer's content_locations resolve to at least one file.

    Excludes matches under .venv/ and .git/ so vendored CLAUDE.md files do
    not satisfy the Layer 1 '**\/CLAUDE.md' existence check.

    Returns a list of violation strings (empty = all layers resolve).
    """
    violations: list[str] = []
    layers = contract.get("layers", [])
    for layer_entry in layers:
        layer_num = layer_entry.get("layer", "?")
        layer_name = layer_entry.get("name", "")
        for glob_pattern in layer_entry.get("content_locations", []):
            candidates = list(ROOT.glob(glob_pattern))
            live = [p for p in candidates if ".venv" not in p.parts and ".git" not in p.parts]
            if not live:
                violations.append(f"layer {layer_num} ({layer_name}): no files match {glob_pattern!r}")
    return violations


def has_invariants_block(prompt_path: Path) -> bool:
    """Whether the file carries a fenced ``## Behavioural Invariants`` block, parseable or not."""
    return _INVARIANTS_PATTERN.search(prompt_path.read_text(encoding="utf-8")) is not None


def parse_invariants(prompt_path: Path) -> dict[str, object]:
    """Parse ``## Behavioural Invariants`` YAML block from a prompt file.

    Returns a dict of rule name -> the value as written.
    Returns empty dict if no section found or YAML is invalid.
    """
    try:
        content = prompt_path.read_text(encoding="utf-8")
    except OSError:
        return {}

    match = _INVARIANTS_PATTERN.search(content)
    if not match:
        return {}

    yaml_text = match.group(1)
    try:
        data = yaml.safe_load(yaml_text)
    except Exception:
        return {}

    if not isinstance(data, dict):
        return {}

    return {str(k): v for k, v in data.items()}
