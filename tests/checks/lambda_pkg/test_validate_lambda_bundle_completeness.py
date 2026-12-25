"""Tests for validate_lambda_bundle_completeness()."""

import sys
from unittest.mock import MagicMock, patch

from scripts.checks import _common
from scripts.checks.lambda_pkg.validate_lambda_bundle_completeness import validate_lambda_bundle_completeness
from tests.fixtures.declared_outcome import declared


class TestValidateLambdaBundleCompleteness:
    """Tests for validate_lambda_bundle_completeness() -- bundle check wrapper."""

    def test_passes_when_cmd_check_bundles_returns_zero(self) -> None:
        mock_lm = MagicMock()
        mock_lm.cmd_check_bundles.return_value = 0
        with patch.dict(sys.modules, {"scripts.lambda_manifest": mock_lm}):
            failed: list[str] = []
            validate_lambda_bundle_completeness(failed)
        assert failed == []

    def test_fails_when_cmd_check_bundles_returns_nonzero(self) -> None:
        mock_lm = MagicMock()
        mock_lm.cmd_check_bundles.return_value = 1
        with patch.dict(sys.modules, {"scripts.lambda_manifest": mock_lm}):
            failed: list[str] = []
            validate_lambda_bundle_completeness(failed)
        assert "Lambda bundle completeness" in failed

    def test_fails_on_import_error(self) -> None:
        with patch.dict(sys.modules, {"scripts.lambda_manifest": None}):
            failed: list[str] = []
            validate_lambda_bundle_completeness(failed)
        assert "Lambda bundle completeness" in failed

    def test_fails_on_unexpected_exception(self) -> None:
        mock_lm = MagicMock()
        mock_lm.cmd_check_bundles.side_effect = RuntimeError("staging failed")
        with patch.dict(sys.modules, {"scripts.lambda_manifest": mock_lm}):
            failed: list[str] = []
            validate_lambda_bundle_completeness(failed)
        assert "Lambda bundle completeness" in failed


def test_declares_the_bundles_that_are_not_stubs() -> None:
    mock_lm = MagicMock()
    mock_lm.cmd_check_bundles.return_value = 0
    mock_lm.load_all.return_value = {"a": MagicMock(status="active"), "b": MagicMock(status="stub")}
    with patch.dict(sys.modules, {"scripts.lambda_manifest": mock_lm}):
        assert declared(validate_lambda_bundle_completeness) == ("examined", 1)


def test_puts_the_root_on_the_path_only_while_it_runs() -> None:
    root = str(_common.ROOT)
    seen: list[bool] = []
    mock_lm = MagicMock()
    mock_lm.cmd_check_bundles.side_effect = lambda _: seen.append(root in sys.path) or 0
    mock_lm.load_all.return_value = {}
    with (
        patch.object(sys, "path", [p for p in sys.path if p != root]),
        patch.dict(sys.modules, {"scripts.lambda_manifest": mock_lm}),
    ):
        validate_lambda_bundle_completeness([])
        assert root not in sys.path
    assert seen == [True]
