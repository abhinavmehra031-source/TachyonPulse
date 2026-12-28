"""
tests/test_diff_cli.py
----------------------
CLI integration tests for the `tachyonpulse diff` command.
"""

from __future__ import annotations

import json
import os
import sys

from click.testing import CliRunner

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tachyonpulse.cli import main


def _write_folded(path, text):
    path.write_text(text)


def _write_samples_json(path, samples):
    path.write_text(json.dumps(samples))


def _sample(leaf_name, count):
    return [
        {
            "pid": 1, "tid": 1, "ts": 0.0,
            "frames": [
                {"file": "mod.py", "line": 1, "name": "outer"},
                {"file": "mod.py", "line": 5, "name": leaf_name},
            ],
        }
        for _ in range(count)
    ]


class TestDiffCLI:
    def test_diff_folded_table_output(self, tmp_path):
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            _write_folded(tmp_path / "a.folded", "func_a;func_b 100\n")
            _write_folded(tmp_path / "b.folded", "func_a;func_b 300\n")
            result = runner.invoke(
                main, ["diff", "a.folded", "b.folded", "--threshold", "10"]
            )
            assert result.exit_code == 0, result.output
            assert "REGRESSED" in result.output
            assert "func_b" in result.output
        finally:
            os.chdir(orig)

    def test_diff_json_output(self, tmp_path):
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            _write_samples_json(tmp_path / "a.json", _sample("base_fn", 100))
            _write_samples_json(tmp_path / "b.json", _sample("base_fn", 300))
            result = runner.invoke(
                main, ["diff", "a.json", "b.json", "--format", "json"]
            )
            assert result.exit_code == 0, result.output
            data = json.loads(result.output)
            assert "by_classification" in data
            assert data["by_classification"].get("REGRESSED", 0) >= 1
        finally:
            os.chdir(orig)

    def test_diff_export_writes_file(self, tmp_path):
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            _write_samples_json(tmp_path / "a.json", _sample("base_fn", 100))
            _write_samples_json(tmp_path / "b.json", _sample("base_fn", 300))
            result = runner.invoke(
                main, ["diff", "a.json", "b.json", "--format", "json",
                       "--export", "report.json"]
            )
            assert result.exit_code == 0, result.output
            assert (tmp_path / "report.json").exists()
            data = json.loads((tmp_path / "report.json").read_text())
            assert "results" in data
        finally:
            os.chdir(orig)

    def test_diff_identical_no_regressions(self, tmp_path):
        runner = CliRunner()
        orig = os.getcwd()
        os.chdir(tmp_path)
        try:
            _write_folded(tmp_path / "a.folded", "func_a 100\n")
            _write_folded(tmp_path / "b.folded", "func_a 100\n")
            result = runner.invoke(main, ["diff", "a.folded", "b.folded"])
            assert result.exit_code == 0, result.output
        finally:
            os.chdir(orig)

    def test_diff_path_traversal_rejected(self):
        runner = CliRunner()
        result = runner.invoke(main, ["diff", "/etc/hostname", "/etc/hostname"])
        assert result.exit_code != 0
