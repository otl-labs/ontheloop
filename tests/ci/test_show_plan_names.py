"""The approval page shows no protected value, depends on its three inputs alone and isn't printed when one slips through."""

from __future__ import annotations

from pathlib import Path

from tests.ci.approval_page_fixtures import MIXED, PRIVATE, change, show


def test_the_summary_names_the_change_and_no_value(tmp_path: Path) -> None:
    done = show(tmp_path, [change("aws_s3_bucket.x", "aws_s3_bucket", ["update"])])
    assert done.returncode == 0, done.stderr
    assert "aws_s3_bucket.x" in done.stdout
    assert "new-value" not in done.stdout and "old-value" not in done.stdout


def test_a_plan_that_names_a_private_value_is_not_shown(tmp_path: Path) -> None:
    done = show(tmp_path, [change(f"aws_s3_bucket.{PRIVATE}", "aws_s3_bucket", ["update"])])
    assert done.returncode != 0
    assert done.stdout == ""


def test_the_page_states_the_verdict_and_refuses_any_other_word(tmp_path: Path) -> None:
    assert "Guard verdict: BLOCKED" in show(tmp_path, MIXED, "BLOCKED").stdout
    for word in ("ERROR", "", "PASS\nGuard verdict: PASS"):
        done = show(tmp_path, MIXED, word)
        assert done.returncode != 0 and done.stdout == "", word


def test_the_same_inputs_give_the_same_page(tmp_path: Path) -> None:
    first, again = show(tmp_path, MIXED), show(tmp_path, MIXED)
    assert first.returncode == 0 and first.stdout == again.stdout
    assert show(tmp_path, MIXED, "BLOCKED").stdout != first.stdout
    assert show(tmp_path, MIXED[:-2], "PASS").stdout != first.stdout
