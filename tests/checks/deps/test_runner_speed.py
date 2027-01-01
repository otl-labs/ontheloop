"""scripts/checks/deps/runner_speed.py -- the runner-speed gauge. No test here asserts how long anything takes."""

from __future__ import annotations

import builtins
import gc
import hashlib
import io
import itertools
import time
from pathlib import Path

import pytest

from scripts.checks.deps import runner_speed

# One row per version of the work: a changed loop, source text or repeat count fails until it has its own version.
_PINNED = {
    1: {
        "loop_result": 2073299904,
        "source_sha256": "92c694bef412eb60b9981fd56e50a1a1e776f166f1ce1b13cad9dad0c90cd671",  # pragma: allowlist secret
        "samples": 5,
        "usual_parse_ms": 8.8,
    },
}


class TestMeasure:
    def test_the_work_is_the_work_its_version_names(self) -> None:
        pinned = _PINNED[runner_speed.VERSION]
        assert runner_speed._loop() == pinned["loop_result"]
        assert hashlib.sha256(runner_speed._source().encode("utf-8")).hexdigest() == pinned["source_sha256"]
        assert runner_speed._SAMPLES == pinned["samples"]

    def test_the_reading_carries_every_field(self) -> None:
        reading = runner_speed.measure()

        assert reading is not None
        assert set(reading) == {"version", "loop_ms", "parse_ms", "cpu_model", "cpu_count", "python"}
        assert reading["version"] == runner_speed.VERSION
        for key in ("loop_ms", "parse_ms"):
            assert len(reading[key]) == 5
            assert min(reading[key]) > 0
        assert reading["cpu_count"]
        assert reading["python"]

    def test_every_sample_is_timed_on_perf_counter_and_never_on_monotonic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        reads = itertools.count()
        monkeypatch.setattr(time, "perf_counter", lambda: float(next(reads)))
        monkeypatch.setattr(time, "monotonic", lambda: pytest.fail("the gauge read time.monotonic"))

        reading = runner_speed.measure()

        assert reading is not None
        assert reading["loop_ms"] == [1000.0] * 5
        assert reading["parse_ms"] == [1000.0] * 5
        assert next(reads) == 20

    @pytest.mark.parametrize("was_enabled", [True, False])
    def test_garbage_collection_is_off_for_the_samples_and_put_back(
        self, monkeypatch: pytest.MonkeyPatch, was_enabled: bool
    ) -> None:
        during: list[bool] = []
        monkeypatch.setattr(runner_speed, "_loop", lambda: during.append(gc.isenabled()))
        found = gc.isenabled()
        try:
            gc.enable() if was_enabled else gc.disable()
            runner_speed.measure()
            assert during == [False] * 5
            assert gc.isenabled() is was_enabled
        finally:
            gc.enable() if found else gc.disable()

    def test_a_failing_sample_is_null_one_line_and_leaves_garbage_collection_on(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
    ) -> None:
        def _fail() -> None:
            raise RuntimeError("no timer")

        monkeypatch.setattr(runner_speed, "_loop", _fail)
        found = gc.isenabled()
        gc.enable()
        try:
            assert runner_speed.measure() is None
            assert gc.isenabled()
        finally:
            gc.enable() if found else gc.disable()
        lines = capsys.readouterr().out.splitlines()
        assert len(lines) == 1
        assert "no timer" in lines[0]

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("processor\t: 0\nmodel name\t: Example CPU @ 2.00GHz\nmodel name\t: Other\n", "Example CPU @ 2.00GHz"),
            ("processor\t: 0\n", None),
            (None, None),
        ],
    )
    def test_cpu_model_is_the_first_model_name_or_null(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: str | None, expected: str | None
    ) -> None:
        cpuinfo = tmp_path / "cpuinfo"
        if content is not None:
            cpuinfo.write_text(content, encoding="utf-8")
        monkeypatch.setattr(runner_speed, "_CPUINFO", cpuinfo)

        reading = runner_speed.measure()

        assert reading is not None
        assert reading["cpu_model"] == expected

    def test_no_file_but_cpuinfo_is_opened(self, monkeypatch: pytest.MonkeyPatch) -> None:
        opened: list[str] = []
        real_open = io.open

        def _recording_open(file: object, *args: object, **kwargs: object):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(io, "open", _recording_open)
        monkeypatch.setattr(builtins, "open", _recording_open)

        runner_speed.measure()

        assert set(opened) <= {"/proc/cpuinfo"}


def test_slowness_is_the_fastest_parse_sample_over_the_usual_one() -> None:
    assert runner_speed.USUAL_PARSE_MS == _PINNED[runner_speed.VERSION]["usual_parse_ms"]
    reading = {"version": runner_speed.VERSION, "loop_ms": [1.0], "parse_ms": [99.0, 11.0, 12.0]}
    assert runner_speed.slowness(reading) == pytest.approx(1.25)
    assert runner_speed.slowness({**reading, "version": runner_speed.VERSION + 1}) is None
    assert runner_speed.slowness(None) is None
