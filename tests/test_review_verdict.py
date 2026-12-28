"""Tests for scripts/ci/review_verdict.py (T2.39 / rec-2658 forward-fix).

Asserts the PROCEED/REVISE/STARVED partition is mutually exclusive and total, and that
classification still survives leading/trailing/interleaved CLI or npm diagnostic noise around
the JSON result envelope -- the shape claude_p_retry.sh produced when it merged stderr into its
output file (rec-2658), which a naive json.load would break on.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from scripts.ci import review_verdict
from scripts.ci.review_verdict import (
    PROCEED,
    REVISE,
    STARVED,
    classify,
    main,
    reason_block,
    reason_line,
    revise_reason,
    revise_reason_block,
)

# ---------------------------------------------------------------------------
# Envelope builders
# ---------------------------------------------------------------------------


def _success_envelope(result: str) -> str:
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": result,
            "session_id": "sess-1",
            "num_turns": 3,
            "usage": {"input_tokens": 100, "output_tokens": 20},
        }
    )


def _max_turns_envelope() -> str:
    return json.dumps(
        {
            "type": "result",
            "subtype": "error_max_turns",
            "is_error": True,
            "result": "",
            "session_id": "sess-2",
            "num_turns": 10,
        }
    )


def _api_error_envelope() -> str:
    return json.dumps(
        {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": "",
            "session_id": "sess-3",
        }
    )


_NPM_NOISE_PREFIX = (
    "npm warn deprecated some-package@1.0.0: no longer maintained\n"
    "npm warn config also Please replace usage of config flag --also...\n"
)
_CLI_TRACE_SUFFIX = (
    "\n[claude] session ended after reaching the configured turn limit\n[claude] exiting with non-zero status\n"
)


# ---------------------------------------------------------------------------
# Clean JSON classification
# ---------------------------------------------------------------------------


def test_proceed_json_classifies_proceed() -> None:
    assert classify(_success_envelope("PROCEED")) == PROCEED


def test_proceed_json_with_trailing_newline_classifies_proceed() -> None:
    assert classify(_success_envelope("PROCEED\n")) == PROCEED


def test_revise_json_classifies_revise() -> None:
    assert classify(_success_envelope("REVISE this touches a destroy on the prod bucket")) == REVISE


def test_max_turns_classifies_starved() -> None:
    assert classify(_max_turns_envelope()) == STARVED


def test_api_exhausted_error_classifies_starved() -> None:
    assert classify(_api_error_envelope()) == STARVED


def test_empty_result_no_verdict_token_classifies_starved() -> None:
    # A "success" envelope that nonetheless emitted no PROCEED/REVISE token -- the no-verdict
    # class (T2.39 c1). Never an implicit PROCEED, never an implicit REVISE.
    assert classify(_success_envelope("")) == STARVED


def test_success_with_prose_but_no_token_classifies_starved() -> None:
    assert classify(_success_envelope("I looked at the plan and it seems fine overall.")) == STARVED


# ---------------------------------------------------------------------------
# Stderr-interleaved input (the shape claude_p_retry.sh produced while it merged 2>&1).
# rec-2658's max-turns runs were exactly when this noise appeared -- the parser stays tolerant of it.
# ---------------------------------------------------------------------------


def test_proceed_survives_leading_and_trailing_stderr_noise() -> None:
    contaminated = _NPM_NOISE_PREFIX + _success_envelope("PROCEED") + _CLI_TRACE_SUFFIX
    assert classify(contaminated) == PROCEED


def test_max_turns_survives_leading_and_trailing_stderr_noise() -> None:
    contaminated = _NPM_NOISE_PREFIX + _max_turns_envelope() + _CLI_TRACE_SUFFIX
    assert classify(contaminated) == STARVED


def test_revise_survives_leading_and_trailing_stderr_noise() -> None:
    contaminated = _NPM_NOISE_PREFIX + _success_envelope("REVISE unsafe destroy") + _CLI_TRACE_SUFFIX
    assert classify(contaminated) == REVISE


def test_last_of_multiple_json_objects_wins() -> None:
    # A stray unrelated JSON blob (e.g. an npm --json warning) appears before the real result --
    # the LAST well-formed envelope must be the one classified, not the first.
    noise_json = json.dumps({"npm_warning": "deprecated", "level": "warn"})
    contaminated = noise_json + "\n" + _success_envelope("PROCEED")
    assert classify(contaminated) == PROCEED


def test_last_of_multiple_json_objects_wins_starved_case() -> None:
    contaminated = _success_envelope("PROCEED") + "\n" + _max_turns_envelope()
    # A retried transcript concatenated in order -- the LAST envelope (the actual final outcome)
    # governs, not an earlier one.
    assert classify(contaminated) == STARVED


def test_json_object_embedded_mid_stderr_line_does_not_break_scan() -> None:
    # A stderr diagnostic line that itself contains an unbalanced or partial '{' must not abort
    # the scan for the real envelope later in the text.
    contaminated = 'npm warn odd-line: {"partial\n' + _success_envelope("PROCEED")
    assert classify(contaminated) == PROCEED


# ---------------------------------------------------------------------------
# No parseable JSON at all -- raw-text fallback.
# ---------------------------------------------------------------------------


def test_no_json_at_all_with_revise_token_classifies_revise() -> None:
    assert classify("Reviewing the plan...\nREVISE the IAM policy is too broad\n") == REVISE


def test_no_json_at_all_with_proceed_token_classifies_proceed() -> None:
    assert classify("Reviewing the plan...\nPROCEED\n") == PROCEED


def test_totally_empty_input_classifies_starved() -> None:
    assert classify("") == STARVED


def test_pure_noise_no_tokens_classifies_starved() -> None:
    assert classify(_NPM_NOISE_PREFIX + _CLI_TRACE_SUFFIX) == STARVED


def test_malformed_json_fragment_classifies_starved() -> None:
    assert classify('{"result": "PROC') == STARVED


# ---------------------------------------------------------------------------
# Mutual exclusivity / totality (T2.39 c3): every input maps to exactly one class.
# ---------------------------------------------------------------------------

_ALL_SAMPLE_INPUTS = [
    _success_envelope("PROCEED"),
    _success_envelope("REVISE nope"),
    _success_envelope(""),
    _max_turns_envelope(),
    _api_error_envelope(),
    "",
    "no json here, no tokens either",
    "PROCEED",
    "REVISE bad",
    _NPM_NOISE_PREFIX + _success_envelope("PROCEED") + _CLI_TRACE_SUFFIX,
    _NPM_NOISE_PREFIX + _max_turns_envelope() + _CLI_TRACE_SUFFIX,
]


@pytest.mark.parametrize("raw", _ALL_SAMPLE_INPUTS)
def test_classify_always_returns_exactly_one_known_class(raw: str) -> None:
    result = classify(raw)
    assert result in (PROCEED, REVISE, STARVED)


def test_partition_is_mutually_exclusive_across_samples() -> None:
    # Sanity: PROCEED-tagged samples never classify as REVISE/STARVED and vice versa, given the
    # curated expectations below.
    expectations = {
        _success_envelope("PROCEED"): PROCEED,
        _success_envelope("REVISE nope"): REVISE,
        _max_turns_envelope(): STARVED,
        _api_error_envelope(): STARVED,
        _success_envelope(""): STARVED,
    }
    for raw, expected in expectations.items():
        got = classify(raw)
        assert got == expected
        others = {PROCEED, REVISE, STARVED} - {expected}
        assert got not in others


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def _write(tmp_path: Path, content: str) -> str:
    target = tmp_path / "review.txt"
    target.write_text(content, encoding="utf-8")
    return str(target)


def test_main_proceed_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    path = _write(tmp_path, _success_envelope("PROCEED"))
    assert main([path]) == 0
    assert capsys.readouterr().out.strip() == PROCEED


def test_main_revise_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    path = _write(tmp_path, _success_envelope("REVISE too risky"))
    assert main([path]) == 2
    assert capsys.readouterr().out.strip() == REVISE


def test_main_starved_exits_one(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    path = _write(tmp_path, _max_turns_envelope())
    assert main([path]) == 1
    assert capsys.readouterr().out.strip() == STARVED


def test_main_missing_file_classifies_starved_not_revise(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    # An unreadable transcript is a reviewer-infra failure, not a rejection -- must never exit 2
    # (which would red the convergence record for an I/O problem).
    assert main([str(tmp_path / "does_not_exist.txt")]) == 1
    assert capsys.readouterr().out.strip() == STARVED


def test_main_usage_error_no_args() -> None:
    assert main([]) == 1


def test_main_usage_error_too_many_args() -> None:
    assert main(["a", "b"]) == 1


def test_main_stderr_interleaved_transcript_proceed(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    contaminated = _NPM_NOISE_PREFIX + _success_envelope("PROCEED") + _CLI_TRACE_SUFFIX
    path = _write(tmp_path, contaminated)
    assert main([path]) == 0
    assert capsys.readouterr().out.strip() == PROCEED


# ---------------------------------------------------------------------------
# revise_reason / --reason
# ---------------------------------------------------------------------------


def test_revise_reason_collapses_multiline() -> None:
    raw = _success_envelope("REVISE: first line\n\nsecond   line\tthird")
    assert revise_reason(raw) == "first line second line third"


def test_revise_reason_redacts_arn_and_account_id() -> None:
    acct_a, acct_b = "1" * 12, "2" * 12
    arn = f"arn:aws:iam::{acct_a}:role/x"
    out = revise_reason(_success_envelope(f"REVISE role {arn} in account {acct_b}"))
    assert acct_a not in out and acct_b not in out
    assert "[ARN]" in out and "[ACCOUNT_ID]" in out


@pytest.mark.parametrize("reason", ["::error::boom", "\n::warning::x", "- ::error::y"])
def test_revise_reason_never_yields_workflow_command_line(reason: str) -> None:
    out = revise_reason(_success_envelope("REVISE " + reason))
    assert "\n" not in out
    assert not out.startswith("::")


def test_revise_reason_empty() -> None:
    assert revise_reason(_success_envelope("REVISE")) == "(no reason given)"


def test_revise_reason_raw_text_fallback() -> None:
    assert revise_reason("noise\nREVISE too broad\n") == "too broad"


def test_reason_cli_revise_proceed_and_unreadable(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    rev = _write(tmp_path, _success_envelope("REVISE digest truncated"))
    assert main(["--reason", rev]) == 0
    assert capsys.readouterr().out.strip() == "digest truncated"
    pro = tmp_path / "p.json"
    pro.write_text(_success_envelope("PROCEED"))
    assert main(["--reason", str(pro)]) == 0
    assert capsys.readouterr().out.strip() == "(no reason given)"
    assert main(["--reason", str(tmp_path / "nope")]) == 0
    assert capsys.readouterr().out.strip() == "(transcript unreadable)"


def test_one_argument_contract_unchanged_with_reason_as_filename(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    path = _write(tmp_path, _success_envelope("REVISE nope"))
    assert main([path]) == 2
    assert capsys.readouterr().out.strip() == REVISE


# ---------------------------------------------------------------------------
# The published reason: whole, contained, and cut only with a visible note (rec-5229)
# ---------------------------------------------------------------------------


class TestPublishableReason:
    def test_block_keeps_line_breaks_bold_and_lists(self) -> None:
        out = revise_reason_block(_success_envelope("REVISE: first\n\n- **bold** item\n- second\n"))
        assert out == "> first\n>\n> - **bold** item\n> - second"

    def test_bold_token_leaves_no_stray_markers(self) -> None:
        assert revise_reason(_success_envelope("REVISE:** too broad")) == "too broad"

    def test_open_fence_stays_inside_the_quote(self) -> None:
        out = reason_block("see this\n```\nunclosed")
        assert all(line.startswith(">") for line in out.split("\n"))

    @pytest.mark.parametrize("opener", ["<!--", "<details>", "</div>", "<?x"])
    def test_raw_html_is_shown_as_text(self, opener: str) -> None:
        out = reason_block(f"{opener} hidden")
        assert opener not in out and f"< {opener[1:]}" in out

    def test_comparison_is_left_alone(self) -> None:
        assert reason_block("a < 3") == "> a < 3"

    def test_legacy_runner_command_is_broken_up_in_both_forms(self) -> None:
        for publish in (reason_line, reason_block):
            out = publish("text ##[error]boom")
            assert "##[" not in out and "## [error]boom" in out

    def test_control_characters_are_dropped(self) -> None:
        assert reason_line("a\x1b\x07b") == "ab"

    @pytest.mark.parametrize("publish", [revise_reason, revise_reason_block])
    def test_envelope_reason_is_cut_at_8000_with_a_note(self, publish) -> None:
        whole = publish(_success_envelope("REVISE " + "a" * 8000))
        assert whole.count("a") == 8000 and "TRUNCATED" not in whole
        cut = publish(_success_envelope("REVISE " + "a" * 9000))
        assert "a" * 8000 in cut and "a" * 8001 not in cut
        assert cut.endswith("[TRUNCATED: first 8000 of 9000 characters shown]")

    def test_block_note_sits_below_the_quote(self) -> None:
        assert reason_block("a" * 20, 10) == "> " + "a" * 10 + "\n\n[TRUNCATED: first 10 of 20 characters shown]"

    @pytest.mark.parametrize("publish", [revise_reason, revise_reason_block])
    def test_without_an_envelope_the_bound_stays_500(self, publish) -> None:
        out = publish("REVISE " + "a" * 900)
        assert "a" * 500 in out and "a" * 501 not in out
        assert "first 500 of 900 characters shown" in out

    def test_arn_across_the_cut_is_redacted_before_cutting(self) -> None:
        arn = f"arn:aws:iam::{'1' * 12}:role/some-role-name"
        out = reason_line("x " * 10 + arn, 30)
        assert "arn:" not in out and "1111" not in out

    @pytest.mark.parametrize(("publish", "empty"), [(reason_line, "(no reason given)"), (reason_block, "> (no reason given)")])
    def test_empty_reason(self, publish, empty: str) -> None:
        assert publish(" \n ") == empty

    @pytest.mark.parametrize("text", ["- one\n- two", "**Risk:** high", "-1 replicas"])
    def test_plain_text_keeps_its_leading_markers(self, text: str) -> None:
        assert reason_line(text) == " ".join(text.split("\n"))
        assert reason_block(text) == "\n".join(f"> {line}" for line in text.split("\n"))

    def test_unicode_spaces_separate_words(self) -> None:
        assert reason_line("a\xa0b\u2003c") == "a b c"

    @pytest.mark.parametrize("prefix", ["", "- ", "1. "])
    def test_link_reference_definition_stays_visible(self, prefix: str) -> None:
        assert reason_block(f"{prefix}[//]: # (hidden)") == f"> {prefix}\\[//]: # (hidden)"

    def test_ordinary_link_is_left_alone(self) -> None:
        assert reason_block("[a](https://example.com): b") == "> [a](https://example.com): b"

    def test_non_string_result_gives_no_reason(self) -> None:
        assert revise_reason(json.dumps({"type": "result", "result": None})) == "(no reason given)"

    def test_repo_root_is_added_to_the_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        root = str(Path(review_verdict.__file__).resolve().parents[2])
        monkeypatch.setattr(sys, "path", [p for p in sys.path if p != root])
        assert reason_line("plain") == "plain"
        assert sys.path[0] == root

    def test_reason_block_cli(self, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
        path = _write(tmp_path, _success_envelope("REVISE one\ntwo"))
        assert main(["--reason-block", path]) == 0
        assert capsys.readouterr().out == "> one\n> two\n"


def test_is_error_with_unknown_subtype_and_no_token_classifies_starved() -> None:
    raw = json.dumps({"type": "result", "subtype": "error_other", "is_error": True, "result": "boom"})
    assert classify(raw) == STARVED


def test_module_docstring_describes_stdout_only_wrapper() -> None:
    doc = review_verdict.__doc__ or ""
    assert "only claude's stdout" in doc and "<output_file>.stderr" in doc
    assert "2>&1" not in doc
