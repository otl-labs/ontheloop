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

from scripts.ops_portal.registered_probes import (  # noqa: F401 -- kept importable here
    ASSERT_FLAG_RE,
    CONTROL_OPERATORS,
    _registered_probes,
    control_segments,
    probe_assert_tokens,
    pytest_in_command_position,
    registered_probe,
    registered_probe_error,
    starts_with_registered_probe,
)
from scripts.paths import current

logger = logging.getLogger(__name__)

_GREP_NEGATION_FLAGS = frozenset({"-v", "--invert-match", "-L", "--files-without-match"})
_COMPARISON_FLAGS = frozenset({"-eq", "-ne", "-gt", "-lt", "-ge", "-le"})
_PYTEST_BARE_PATH_RE = re.compile(r"\bpytest\s+(?:-\S+\s+)*[\"']?(tests/[^\s\"']+?\.py)(::[^\s\"']+)?[\"']?")

_DECIDABLE_HEADS = frozenset({"grep", "rg", "test", "[", "wc"})


def _classify_non_discriminating(cmd: str) -> tuple[bool, str]:
    """Classification of a presumptively non-discriminating acceptance probe.

    Never executes `cmd` (Decision 103: no new acceptance machinery). Returns (True, reason)
    for either of two shapes that pass identically whether or not the underlying defect was
    fixed:

    (a) A LONE grep/rg invocation for a plain literal, carrying no negation flag
        (-v/--invert-match/-L/--files-without-match), no comparison-style count assertion
        (-eq/-ne/-gt/-lt/-ge/-le/==/!=), and no chained second assertion (&& or |). Segmented via
        control_segments (Decision 201 quote-aware fix) rather than a naive str.split("|"),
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
    segments = control_segments(cmd)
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
    a pytest command carrying a ::node_id (pytest_in_command_position with a bare "pytest" token: a
    mention, an environment prefix or a launcher is not one), or it carries a declared
    `--assert-<name>` exit-contract flag (the already-ratified idiom at
    scripts/ci_rca/probe_health.py:239 and scripts/preflight/ci_rca_gauges.py:438)."""
    if not tokens:
        return False
    if tokens[0] in _DECIDABLE_HEADS:
        return True
    if "pytest" in tokens and pytest_in_command_position(tokens) and any("::" in t for t in tokens):
        return True
    return any(ASSERT_FLAG_RE.match(t) for t in tokens)


def _strip_backticks(cmd: str) -> str:
    """The command with one wrapping backtick pair removed (a backtick-wrapped command is the same command)."""
    return cmd[1:-1].strip() if len(cmd) >= 2 and cmd.startswith("`") and cmd.endswith("`") else cmd


def is_pure_node_id_command(cmd: str) -> bool:
    """True when `cmd`, as given, is a pytest invocation (in command position) of node ids that the trailer census
    routes through the junit closure (single_node_chain), so the node-id grammar is defined once. The words are read
    again with comments kept: the grammar drops a leading comment line, and the census never closes such a command."""
    from scripts.rec_trailer_acceptance_junit import GRAMMAR_SINGLE_NODE_CHAIN, classify_grammar

    try:
        tokens = shlex.split(cmd)
    except ValueError:
        return False
    return classify_grammar(cmd).arm == GRAMMAR_SINGLE_NODE_CHAIN and pytest_in_command_position(tokens)


_SHELL_OPERATORS = frozenset("&;|<>()")


def _active_shell_syntax(cmd: str) -> Optional[str]:
    """The first character bash would act on beyond plain words and quotes (a newline, an expansion, a control operator,
    a redirection or a subshell), else None. A scan that follows bash quoting; it never runs the text."""
    quote = ""
    chars = iter(cmd)
    for ch in chars:
        if ch in "\n\r":
            return "a newline"
        if quote == "'":
            quote = "" if ch == "'" else quote
        elif ch == "\\":
            if next(chars, "\n") in "\n\r":
                return "a newline"
        elif ch in "$`":
            return ch
        elif quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in _SHELL_OPERATORS:
            return ch
    return None


def _asks_for_help(token: str) -> bool:
    return token.startswith("--h") or re.fullmatch(r"-[a-zA-Z]*h[a-zA-Z]*", token) is not None


def _not_closable_reason(cmd: str, source: str) -> Optional[str]:
    if len(cmd) >= 2 and cmd.startswith("`") and cmd.endswith("`"):
        return "the command is wrapped in backticks; closure reads the raw text, so drop them"
    if is_pure_node_id_command(cmd) or starts_with_registered_probe(cmd, source):
        found = _active_shell_syntax(cmd)
        if found:
            return f"the command carries shell syntax ({found}) outside single quotes; name plain arguments only"
        if any(_asks_for_help(t) for t in control_segments(cmd)[0]):
            return "a help flag exits 0 without checking anything"
        return None
    return "it is neither of the admitted shapes"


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
        segments = control_segments(_strip_backticks(cmd))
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
        refusal = _not_closable_reason(cmd, closable_for_source)
        if refusal:
            registered = _registered_probes(closable_for_source)
            error_msg = (
                f"ERROR: acceptance is not closable for source '{closable_for_source}': {refusal}.\n"
                f"  Command: {cmd}\n"
                "  Admitted shapes: (1) one pytest command of ::node_id targets; (2) one command segment starting "
                f"with a probe registered for the source ({', '.join(registered) if registered else 'none registered'}).\n"
                "  FIX: name the test the fix will add or change, 'bin/venv-python -m pytest tests/<file>.py::<test> -q'; "
                "it need not exist yet. For a wording or document fix, name the test that will pin the text. For a "
                "'grep ... && pytest ...::node' chain, keep only the pytest command. Put any other check in verification.\n"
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
