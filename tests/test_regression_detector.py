"""
tests/test_regression_detector.py
---------------------------------
Unit tests for the CPU regression detector.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tachyonpulse.diff.regression_detector import (
    REGRESSED,
    IMPROVED,
    NEW,
    REMOVED,
    UNCHANGED,
    FunctionProfile,
    RegressionDetector,
    RegressionResult,
    detect_from_files,
)


def _prof(name, cpu, filename="mod.py", lineno=10):
    return FunctionProfile(name=name, filename=filename, lineno=lineno, cpu_time=cpu)


class TestRegressionDetector:
    def test_regressed_function_ranked_by_increase(self):
        baseline = {
            "a@mod.py:10": _prof("a", 10.0),
            "b@mod.py:20": _prof("b", 50.0),
            "c@mod.py:30": _prof("c", 5.0),
        }
        comparison = {
            "a@mod.py:10": _prof("a", 12.0),   # +20%
            "b@mod.py:20": _prof("b", 80.0),   # +60%  -> top regressed
            "c@mod.py:30": _prof("c", 5.0),    # unchanged
        }
        det = RegressionDetector(threshold_percent=10.0)
        results = det.detect(baseline, comparison)
        reg = [r for r in results if r.classification == REGRESSED]
        assert [r.name for r in reg] == ["b", "a"]
        assert reg[0].abs_delta == 30.0
        assert reg[1].abs_delta == 2.0

    def test_classification_improved_unchanged_new_removed(self):
        baseline = {
            "improved@mod.py:1": _prof("improved", 100.0),
            "unchanged@mod.py:2": _prof("unchanged", 50.0),
            "removed@mod.py:3": _prof("removed", 40.0),
        }
        comparison = {
            "improved@mod.py:1": _prof("improved", 50.0),   # -50% -> IMPROVED
            "unchanged@mod.py:2": _prof("unchanged", 52.0), # +4% -> UNCHANGED (threshold 10)
            "new_fn@mod.py:4": _prof("new_fn", 30.0),       # NEW
        }
        det = RegressionDetector(threshold_percent=10.0)
        results = det.detect(baseline, comparison)
        by_name = {r.name: r.classification for r in results}
        assert by_name["improved"] == IMPROVED
        assert by_name["unchanged"] == UNCHANGED
        assert by_name["new_fn"] == NEW
        assert by_name["removed"] == REMOVED

    def test_zero_baseline_safe(self):
        baseline = {}
        comparison = {
            "fn@mod.py:1": _prof("fn", 25.0),
        }
        det = RegressionDetector(threshold_percent=10.0)
        results = det.detect(baseline, comparison)
        assert results[0].classification == NEW
        assert results[0].pct_change is None

    def test_zero_comparison_removed(self):
        baseline = {
            "fn@mod.py:1": _prof("fn", 25.0),
        }
        comparison = {}
        det = RegressionDetector(threshold_percent=10.0)
        results = det.detect(baseline, comparison)
        assert results[0].classification == REMOVED
        assert results[0].pct_change == -100.0

    def test_threshold_configurable(self):
        baseline = {"fn@mod.py:1": _prof("fn", 100.0)}
        comparison = {"fn@mod.py:1": _prof("fn", 115.0)}  # +15%
        det10 = RegressionDetector(threshold_percent=10.0)
        det20 = RegressionDetector(threshold_percent=20.0)
        assert det10.detect(baseline, comparison)[0].classification == REGRESSED
        assert det20.detect(baseline, comparison)[0].classification == UNCHANGED

    def test_negative_threshold_rejected(self):
        with pytest.raises(ValueError):
            RegressionDetector(threshold_percent=-1.0)

    def test_result_to_dict(self):
        r = RegressionResult(
            name="fn", filename="mod.py", lineno=5,
            classification=REGRESSED, baseline_cpu=10.0,
            comparison_cpu=20.0, abs_delta=10.0, pct_change=100.0,
            location="mod.py:5",
        )
        d = r.to_dict()
        assert d["name"] == "fn"
        assert d["location"] == "mod.py:5"
        assert d["classification"] == REGRESSED


class TestDetectFromFiles:
    def _write_samples(self, path, leaf_name, count):
        samples = [
            {
                "pid": 1, "tid": 1, "ts": 0.0,
                "frames": [
                    {"file": "mod.py", "line": 1, "name": "outer"},
                    {"file": "mod.py", "line": 5, "name": leaf_name},
                ],
            }
            for _ in range(count)
        ]
        with open(path, "w") as fh:
            json.dump(samples, fh)

    def test_json_raw_samples_detection(self, tmp_path):
        a = tmp_path / "a.json"
        b = tmp_path / "b.json"
        # Both snapshots contain baseline_fn; regressed_fn grows 10->300 samples.
        self._write_mixed(a, {"baseline_fn": 100, "regressed_fn": 10})
        self._write_mixed(b, {"baseline_fn": 100, "regressed_fn": 300})
        results = detect_from_files(a, b, threshold_percent=10.0)
        names = {r.name: r.classification for r in results}
        assert names["regressed_fn"] == REGRESSED
        assert names["baseline_fn"] == UNCHANGED

    @staticmethod
    def _write_mixed(path, counts):
        samples = []
        for leaf_name, count in counts.items():
            for _ in range(count):
                samples.append({
                    "pid": 1, "tid": 1, "ts": 0.0,
                    "frames": [
                        {"file": "mod.py", "line": 1, "name": "outer"},
                        {"file": "mod.py", "line": 5, "name": leaf_name},
                    ],
                })
        with open(path, "w") as fh:
            json.dump(samples, fh)

    def test_folded_text_detection(self, tmp_path):
        a = tmp_path / "a.folded"
        b = tmp_path / "b.folded"
        a.write_text("func_a;func_b 100\nfunc_c 50\n")
        b.write_text("func_a;func_b 300\nfunc_c 50\n")
        results = detect_from_files(a, b, threshold_percent=10.0)
        names = {r.name: r.classification for r in results}
        assert names["func_b"] == REGRESSED
        # folded text has no location info
        assert any(r.filename == "<folded>" for r in results)
