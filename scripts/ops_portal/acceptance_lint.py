"""Acceptance-command lint for the recommendation writer and its gates (lint_acceptance_command).

Moved out of the retired executor package (rec-5866); its feasibility and run-on-main helpers were deleted with it
(rec-5868).
"""

import logging
import re
import shlex
import shutil
import subprocess
from typing import Optional

from scripts.paths import current

logger = logging.getLogger(__name__)

_GREP_NEGATION_FLAGS = frozenset({"-v", "--invert-match", "-L", "--files-without-match"})
_COMPARISON_FLAGS = frozenset({"-eq", "-ne", "-gt", "-lt", "-ge", "-le"})
_PYTEST_BARE_PATH_RE = re.compile(r"\bpytest\s+(?:-\S+\s+)*[\"']?(tests/[^\s\"']+?\.py)(::[^\s\"']+)?[\"']?")

# Shell control operators a command chain splits on -- shared by _classify_non_discriminating and
# require_decidable so neither ever inherits a splitter's quote-cutting hole independently.
_CONTROL_OPERATORS = frozenset({"&&", "||", "|", ";"})
_DECIDABLE_HEADS = frozenset({"grep", "rg", "test", "[", "wc"})
_ASSERT_FLAG_RE = re.compile(r"^--assert-[\w-]+$")


def _control_segments(cmd: str) -> list[list[str]]:
    """Quote-aware split of `cmd` into argv-token segments on shell control operators (&&, ||,
    |, ;), via shlex(posix=True, punctuation_chars=True) -- quoted content (a grep pattern
    containing a literal '|', for instance) is never mistaken for a control operator, unlike a
    naive str.split("|"). Returns [] on an unparseable (e.g. unbalanced-quote) command, never
    raises."""
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in _CONTROL_OPERATORS:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def _classify_non_discriminating(cmd: str) -> tuple[bool, str]:
    """Classification of a presumptively non-discriminating acceptance probe.

    Never executes `cmd` (Decision 103: no new acceptance machinery). Returns (True, reason)
    for either of two shapes that pass identically whether or not the underlying defect was
    fixed:

    (a) A LONE grep/rg invocation for a plain literal, carrying no negation flag
        (-v/--invert-match/-L/--files-without-match), no comparison-style count assertion
        (-eq/-ne/-gt/-lt/-ge/-le/==/!=), and no chained second assertion (&& or |). Segmented via
        _control_segments (Decision 201 quote-aware fix) rather than a naive str.split("|"),
        which used to cut INSIDE a quoted grep pattern and let a lone grep carrying quoted
        alternation (grep -q 'a\\|b' f) evade this check entirely.
    (b) A bare `pytest <path>.py` invocation with no ::node_id, where <path> already exists on
        disk -- a probe that re-runs an existing, already-passing file gains no new assertion.
        A path that does NOT yet exist is legitimately discriminating (collection error before,
        pass after) and is never flagged here. The path may optionally be wrapped in matching
        single or double quotes; quoting alone does not confer discrimination.

    A `-k <keyword>` selector is deliberately NOT treated as a discrimination signal equivalent
    to ::node_id: tests/CLAUDE.md already bans -k selectors in acceptance commands outright
    ("LLM-generated test names are unpredictable and rename between runs"; use grep to confirm
    the test exists, then ::node_id), and unlike ::node_id a -k keyword can silently substring-
    match an unrelated already-passing test, making it exactly as vacuous as a bare path. A
    command carrying -k with no ::node_id and an existing bare path is correctly refused here,
    steering toward the CLAUDE.md-endorsed ::node_id form rather than being special-cased through.
    """
    segments = _control_segments(cmd)
    if len(segments) == 1:
        tokens = segments[0]
        if tokens and tokens[0] in ("grep", "rg"):
            token_set = set(tokens)
            if (
                not (_GREP_NEGATION_FLAGS & token_set)
                and not (_COMPARISON_FLAGS & token_set)
                and not any("==" in t or "!=" in t for t in tokens)
            ):
                return True, (
                    "a lone grep/rg for a plain literal, with no negation, count assertion or "
                    "chained second assertion, passes identically whether or not the underlying "
                    "defect is fixed"
                )

    pytest_match = _PYTEST_BARE_PATH_RE.search(cmd)
    if pytest_match and pytest_match.group(2) is None:
        test_path = pytest_match.group(1)
        if (current().project_root / test_path).exists():
            return True, (
                f"a bare pytest path with no ::node_id against the already-existing {test_path} "
                "passes identically whether or not a new assertion for this rec was ever added "
                "to that file"
            )

    return False, ""


def _normalize_acceptance(acceptance: object) -> str:
    """Normalize acceptance scalar-or-list to str (T0.12.5 CD.29 shim).

    list[str]: joined with ' && '. Empty list -> ''.
    list[dict] TypedCheck: command field extracted then joined with ' && '.
    str: returned unchanged.
    """
    if isinstance(acceptance, str):
        return acceptance
    if not isinstance(acceptance, list) or not acceptance:
        return ""
    if isinstance(acceptance[0], dict):
        parts = [c.get("command", "") for c in acceptance if isinstance(c, dict)]
    else:
        parts = [str(p) for p in acceptance]
    return " && ".join(p for p in parts if p and p.strip())


def _segment_is_decidable(tokens: list[str]) -> bool:
    """A segment carries a decidable assertion when its argv head is in _DECIDABLE_HEADS, it is
    a pytest invocation carrying a ::node_id (the word "pytest" appears anywhere in the segment
    -- e.g. after `-m` -- with a "::"-bearing token elsewhere in it), or it carries a declared
    `--assert-<name>` exit-contract flag (the already-ratified idiom at
    scripts/ci_rca/probe_health.py:239 and scripts/preflight/ci_rca_gauges.py:438)."""
    if not tokens:
        return False
    if tokens[0] in _DECIDABLE_HEADS:
        return True
    if "pytest" in tokens and any("::" in t for t in tokens):
        return True
    return any(_ASSERT_FLAG_RE.match(t) for t in tokens)


def _strip_backticks(cmd: str) -> str:
    """The command with one wrapping backtick pair removed (a backtick-wrapped command is the same command)."""
    return cmd[1:-1].strip() if len(cmd) >= 2 and cmd.startswith("`") and cmd.endswith("`") else cmd


def registered_probe_error(probe: object) -> Optional[str]:
    """None when `probe` is a registrable closable probe (a non-empty str that is exactly one control segment
    carrying an --assert-<name> token); else a one-line reason."""
    if not isinstance(probe, str):
        return f"probe is not a string ({type(probe).__name__})"
    if not probe.strip():
        return "probe is empty"
    segments = _control_segments(probe)
    if len(segments) != 1:
        return "probe must be exactly one command segment"
    if not any(_ASSERT_FLAG_RE.match(t) for t in segments[0]):
        return "probe carries no --assert-<name> token"
    return None


def probe_assert_tokens(probe: str) -> frozenset[str]:
    """The --assert-<name> tokens of a well-formed probe's one control segment."""
    return frozenset(t for t in _control_segments(probe)[0] if _ASSERT_FLAG_RE.match(t))


_PYTHON_RE = re.compile(r"^(?:python|python3(?:\.\d+)?|venv-python)$")


def _pytest_in_command_position(cmd: str) -> bool:
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    if not tokens:
        return False
    head = tokens[0].rsplit("/", 1)[-1]
    if head == "pytest":
        return True
    return bool(_PYTHON_RE.match(head)) and tokens[1:3] == ["-m", "pytest"]


def is_pure_node_id_command(cmd: str) -> bool:
    """True when `cmd`, as given, is a pytest invocation (in command position) of node ids that the trailer census
    routes through the junit closure (single_node_chain), so the node-id grammar is defined once."""
    from scripts.rec_trailer_acceptance_junit import GRAMMAR_SINGLE_NODE_CHAIN, classify_grammar

    return classify_grammar(cmd).arm == GRAMMAR_SINGLE_NODE_CHAIN and _pytest_in_command_position(cmd)


def _registered_probes(source: str) -> tuple[str, ...]:
    from scripts.ops_portal.rec_write_guidance import load_source_registry

    for entry in load_source_registry():
        if entry.get("canonical_id") == source:
            probes = entry.get("acceptance_probes")
            if not isinstance(probes, list):
                return ()
            return tuple(p for p in probes if registered_probe_error(p) is None)
    return ()


def registered_probe(source: str, assert_token: str) -> str:
    """The one registered probe of `source` whose single control segment carries `assert_token` as a whole token.
    Raises ValueError (naming source, token and match count) unless exactly one matches; never a fallback."""
    matches = [p for p in _registered_probes(source) if assert_token in _control_segments(p)[0]]
    if len(matches) != 1:
        raise ValueError(
            f"registered_probe: source {source!r} has {len(matches)} registered probe(s) carrying {assert_token!r}, expected 1"
        )
    return matches[0]


def _starts_with_registered_probe(cmd: str, source: str) -> bool:
    segments = _control_segments(cmd)
    if len(segments) != 1:
        return False
    for probe in _registered_probes(source):
        probe_tokens = _control_segments(probe)[0]
        if segments[0][: len(probe_tokens)] == probe_tokens:
            return True
    return False


def lint_acceptance_command(
    acceptance: object,
    *,
    require_discrimination: bool = False,
    require_decidable: bool = False,
    closable_for_source: Optional[str] = None,
) -> tuple[bool, Optional[str]]:
    """Validate acceptance command for banned patterns and bash syntax.

    Accepts str | list[str] | list[dict] (CD.29 TypedCheck) per T0.12.5 shim.

    Args:
        acceptance: the acceptance command (or list) to validate.
        require_discrimination: keyword-only, default False. When True, additionally rejects
            presumptively non-discriminating probe shapes (see _classify_non_discriminating) --
            a probe that would pass identically whether or not the rec's fix ever landed.
            Default False keeps every existing caller's behaviour byte-for-byte unchanged.
        require_decidable: keyword-only, default False (Decision 201). When True, refuses a
            command carrying NO segment with a decidable assertion (see _segment_is_decidable) --
            grammar shape only, never node existence, since the test may not exist yet when the
            rec is filed. Default False keeps every existing caller's behaviour byte-for-byte
            unchanged.
        closable_for_source: keyword-only, default None (rec-6320). When set to a source registry canonical_id,
            additionally refuses a command that is neither a pure pytest node-id command nor one control segment
            starting with a probe registered under that source's acceptance_probes. None changes nothing.

    Returns:
        (True, None) if valid, (False, error_msg) if invalid.
    """
    acceptance = _normalize_acceptance(acceptance)
    if not acceptance or not acceptance.strip():
        return True, None

    cmd = acceptance.strip()

    # Check for banned pattern: python -c one-liners
    if re.search(r'\bpython\s+(?:-c|-m\s+)\s*["\']', cmd):
        error_msg = (
            "ERROR: python -c one-liners are banned (nested quotes break on Windows).\n"
            f"  Command: {cmd}\n"
            "  FIX: Use 'python -m pytest tests/test_file.py::TestClass -q' or "
            "'python scripts/validate.py --pre' instead.\n"
        )
        return False, error_msg

    if require_decidable:
        segments = _control_segments(_strip_backticks(cmd))
        if not segments or not any(_segment_is_decidable(seg) for seg in segments):
            error_msg = (
                "ERROR: acceptance probe carries no decidable assertion in any segment.\n"
                f"  Command: {cmd}\n"
                "  FIX: use grep/rg/test/[/wc, a pytest ::node_id, or a declared --assert-<name> "
                "exit contract.\n"
            )
            return False, error_msg

    if require_discrimination:
        non_discriminating, reason = _classify_non_discriminating(_strip_backticks(cmd))
        if non_discriminating:
            error_msg = (
                "ERROR: acceptance probe does not discriminate the fixed tree from the unfixed one.\n"
                f"  Command: {cmd}\n"
                f"  Reason: {reason}\n"
                "  FIX: add a ::node_id to a pytest path, assert a negation or count, or chain a "
                "second assertion (e.g. 'grep -q old_string file && grep -q new_string file').\n"
            )
            return False, error_msg

    if closable_for_source is not None:
        if cmd.startswith("`") and cmd.endswith("`") and len(cmd) >= 2:
            error_msg = (
                f"ERROR: acceptance is not closable for source '{closable_for_source}': the command is wrapped in "
                "backticks.\n"
                f"  Command: {cmd}\n"
                "  FIX: drop the backticks; the closure reads the raw text, where the wrapping changes the verdict.\n"
            )
            return False, error_msg
        if not is_pure_node_id_command(cmd) and not _starts_with_registered_probe(cmd, closable_for_source):
            registered = _registered_probes(closable_for_source)
            error_msg = (
                f"ERROR: acceptance is not closable for source '{closable_for_source}'.\n"
                f"  Command: {cmd}\n"
                "  Admitted shapes: (1) one pytest command of ::node_id targets; (2) one command segment starting "
                f"with a probe registered for the source ({', '.join(registered) if registered else 'none registered'}).\n"
            )
            return False, error_msg

    # Check for multi-word grep patterns with regex operators
    if "grep" in cmd:
        if re.search(r"grep\s+[^\s'\"]*[qEi]*[^\s'\"]*\s+['\"].*[\*\|].*['\"]", cmd):
            error_msg = (
                "WARNING: Multi-word grep pattern detected (may have intended "
                "semantics issue).\n"
                f"  Command: {cmd}\n"
                "  SUGGESTION: Split into chained grep -q calls:\n"
                "    Old: grep -E 'word1.*word2' file\n"
                "    New: grep -q 'word1' file && grep -q 'word2' file\n"
            )
            # Use logger.warning and also print for backward compatibility with some tests
            logger.warning(error_msg)
            print(error_msg)

    # Validate bash syntax (find bash or sh)
    bash_exe = shutil.which("bash") or shutil.which("sh")
    if bash_exe:
        try:
            result = subprocess.run(
                [bash_exe, "-n"],
                input=cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if result.returncode != 0:
                error_msg = (
                    f"ERROR: Bash syntax validation failed for acceptance command.\n"
                    f"  Command: {cmd}\n"
                    f"  Bash error:\n{result.stderr}\n"
                )
                return False, error_msg
        except Exception as e:
            error_msg = f"ERROR: Could not validate bash syntax: {e}\n  Command: {cmd}\n"
            return False, error_msg

    return True, None
