"""Tests for scripts/ops_portal/acceptance_lint.py (lint_acceptance_command; moved from the executor by rec-5866)."""

from unittest.mock import MagicMock, patch

from scripts.ops_portal.acceptance_lint import lint_acceptance_command


class TestLintAcceptanceCommand:
    """Tests for lint_acceptance_command."""

    def test_empty_command_is_valid(self):
        valid, msg = lint_acceptance_command("")
        assert valid is True
        assert msg is None

    def test_none_command_is_valid(self):
        valid, msg = lint_acceptance_command(None)
        assert valid is True
        assert msg is None

    def test_python_c_oneliner_banned(self):
        valid, msg = lint_acceptance_command('python -c "print(1)"')
        assert valid is False
        assert "banned" in msg.lower()

    def test_simple_grep_valid(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("grep -q 'pattern' file.py")
        assert valid is True
        assert msg is None

    def test_pytest_command_valid(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("python -m pytest tests/test_file.py -x -q")
        assert valid is True
        assert msg is None

    @patch("shutil.which", return_value=None)
    def test_no_bash_available_still_valid(self, mock_which):
        valid, msg = lint_acceptance_command("echo hello")
        assert valid is True

    @patch("shutil.which", return_value="/usr/bin/bash")
    @patch("subprocess.run")
    def test_bash_syntax_error_returns_invalid(self, mock_run, mock_which):
        mock_run.return_value = MagicMock(returncode=1, stderr="syntax error")
        valid, msg = lint_acceptance_command("if [[ then")
        assert valid is False
        assert "syntax" in msg.lower()

    @patch("shutil.which", return_value="/usr/bin/bash")
    @patch("subprocess.run")
    def test_bash_syntax_valid_returns_valid(self, mock_run, mock_which):
        mock_run.return_value = MagicMock(returncode=0, stderr="")
        valid, msg = lint_acceptance_command("echo hello && echo world")
        assert valid is True
        assert msg is None


class TestAcceptanceDiscrimination:
    """require_discrimination=True (rec-3220 / PLAN-probe-discrimination-vacuity-alarm): reject
    probe shapes that pass identically whether or not the underlying defect was ever fixed."""

    def test_lone_grep_literal_rejected(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("grep -n foo scripts/checks/registry.py", require_discrimination=True)
        assert valid is False
        assert "discriminate" in msg.lower()

    def test_backtick_wrapped_lone_grep_refused(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("`grep -n foo scripts/checks/registry.py`", require_discrimination=True)
        assert valid is False
        assert "does not discriminate" in msg

    def test_rec_2970_literal_rejected(self):
        # The exact command that closed rec-2970 (2026-08-03) unfixed -- the historical escape
        # this plan exists to refuse.
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "grep -n validate_test_coverage scripts/checks/registry.py",
                require_discrimination=True,
            )
        assert valid is False

    def test_bare_pytest_path_that_exists_rejected(self):
        # rec-3220's own historical acceptance command -- the shape this plan targets.
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "bin/venv-python -m pytest tests/ops_data_portal/test_acceptance_lint.py -q",
                require_discrimination=True,
            )
        assert valid is False
        assert "node_id" in msg

    def test_bare_pytest_path_that_does_not_exist_accepted(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "bin/venv-python -m pytest tests/test_nonexistent_xyz_probe_discrimination.py -q",
                require_discrimination=True,
            )
        assert valid is True
        assert msg is None

    def test_pytest_node_id_accepted_even_though_path_exists(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "bin/venv-python -m pytest tests/ops_data_portal/test_acceptance_lint.py::TestAcceptanceDiscrimination -q",
                require_discrimination=True,
            )
        assert valid is True

    def test_double_quoted_bare_path_that_exists_rejected(self):
        # Quoting alone must not bypass shape-(b) detection (code-review finding).
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                'bin/venv-python -m pytest "tests/ops_data_portal/test_acceptance_lint.py" -q',
                require_discrimination=True,
            )
        assert valid is False
        assert "node_id" in msg

    def test_single_quoted_bare_path_that_exists_rejected(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "bin/venv-python -m pytest 'tests/ops_data_portal/test_acceptance_lint.py' -q",
                require_discrimination=True,
            )
        assert valid is False
        assert "node_id" in msg

    def test_quoted_node_id_accepted_even_though_path_exists(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                'bin/venv-python -m pytest "tests/ops_data_portal/test_acceptance_lint.py::TestAcceptanceDiscrimination" -q',
                require_discrimination=True,
            )
        assert valid is True

    def test_bare_path_with_k_selector_and_no_node_id_still_rejected(self):
        # -k is deliberately NOT treated as discriminating: tests/CLAUDE.md already bans -k
        # selectors in acceptance commands (unpredictable LLM-generated names), and unlike
        # ::node_id a -k keyword can silently substring-match an unrelated already-passing test,
        # so it carries no more discriminating power than the bare path alone.
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "bin/venv-python -m pytest tests/ops_data_portal/test_acceptance_lint.py -k discrimination -q",
                require_discrimination=True,
            )
        assert valid is False
        assert "node_id" in msg

    def test_grep_with_negation_accepted(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("grep -v foo scripts/checks/registry.py", require_discrimination=True)
        assert valid is True

    def test_grep_with_count_assertion_accepted(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "test $(grep -c foo scripts/checks/registry.py) -eq 3", require_discrimination=True
            )
        assert valid is True

    def test_chained_second_assertion_accepted(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command(
                "grep -q old scripts/checks/registry.py && grep -q new scripts/checks/registry.py",
                require_discrimination=True,
            )
        assert valid is True

    def test_require_discrimination_omitted_leaves_existing_verdicts_intact(self):
        # Default-off path: both presumptively non-discriminating shapes stay VALID when the
        # keyword is not passed -- byte-for-byte identical to today's behaviour.
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command("grep -n validate_test_coverage scripts/checks/registry.py")
            assert valid is True
            valid, _ = lint_acceptance_command("bin/venv-python -m pytest tests/ops_data_portal/test_acceptance_lint.py -q")
            assert valid is True


class TestRequireDecidable:
    """require_decidable=True (Decision 201): refuse an acceptance command carrying no decidable
    assertion in any control-operator-separated segment. Grammar shape only -- never node
    existence.

    COHESION NOTE: test_quoted_alternation_is_still_non_discriminating below exercises
    require_discrimination, not require_decidable -- deliberately homed in THIS class (not
    TestAcceptanceDiscrimination) so VP step 9's class-selector graduated shard, which covers
    this whole class, also carries the quote-aware splitter regression VP step 10 waives against.
    """

    def test_quoted_alternation_is_still_non_discriminating(self):
        # Decision 201 regression arm: the pre-existing quote-cutting false-pass in
        # _classify_non_discriminating (a naive chain_parts[0].split("|") cut INSIDE the quoted
        # pattern) let a lone grep carrying quoted alternation evade require_discrimination
        # entirely. Rebuilt on the shared quote-aware _control_segments tokenizer, it is now
        # correctly refused, exactly like the plain-literal control case.
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("grep -q 'a\\|b' f", require_discrimination=True)
            assert valid is False
            assert "discriminate" in msg.lower()
            valid, msg = lint_acceptance_command('grep -qE "a|b" f', require_discrimination=True)
            assert valid is False
            assert "discriminate" in msg.lower()

    def test_prose_refused(self):
        with patch("shutil.which", return_value=None):
            valid, msg = lint_acceptance_command("Manual review", require_decidable=True)
        assert valid is False
        assert "decidable" in msg.lower()

    def test_bare_pytest_path_with_no_node_id_refused(self):
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command("bin/venv-python -m pytest tests/x.py -q", require_decidable=True)
        assert valid is False

    def test_backtick_wrapped_grep_admitted(self):
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command("`grep -q foo bar.py`", require_decidable=True)
        assert valid is True

    def test_pipeline_whose_final_segment_is_grep_admitted(self):
        # The shape scripts/backlog_health/escalate.py's four rollup recs file.
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command(
                "bin/venv-python -m scripts.backlog_health escalate --dry-run 2>&1 | grep -q 'x: 0 findings'",
                require_decidable=True,
            )
        assert valid is True

    def test_declared_assert_flag_exit_contract_admitted(self):
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command(
                "bin/venv-python -m scripts.ci_rca.probe_health --assert-clear", require_decidable=True
            )
        assert valid is True

    def test_pytest_node_id_admitted(self):
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command(
                "bin/venv-python -m pytest tests/x.py::TestClass::test_thing -q", require_decidable=True
            )
        assert valid is True

    def test_a_pytest_mention_decides_nothing(self):
        node = "pytest tests/x.py::test_y"
        with patch("shutil.which", return_value=None):
            for cmd in (f"echo {node}", f"echo {node} && true", f"FOO=1 {node}", f"timeout 60 {node}", f"uv run {node}"):
                assert lint_acceptance_command(cmd, require_decidable=True)[0] is False, cmd
            for cmd in (node, f"cd d && {node}", f"echo {node} && grep -q a b", f"`bin/venv-python -m {node} -q`"):
                assert lint_acceptance_command(cmd, require_decidable=True)[0] is True, cmd

    def test_default_false_leaves_existing_callers_unchanged(self):
        with patch("shutil.which", return_value=None):
            valid, _ = lint_acceptance_command("Manual review")
            assert valid is True
            valid, _ = lint_acceptance_command("bin/venv-python -m pytest tests/x.py -q")
            assert valid is True
