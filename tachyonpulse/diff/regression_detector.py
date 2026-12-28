"""
tachyonpulse/diff/regression_detector.py
----------------------------------------
CPU regression detection between two profiling snapshots.

Each snapshot is aggregated into a per-function "self CPU time" profile:
the number of samples in which a function appears as the leaf (innermost)
frame.  In a sampling profiler, sample count is a CPU-time estimate
(self time), distinct from wall-clock time.

Classification (with configurable percent threshold):
  REGRESSED   - function present in both, CPU time rose by >= threshold %
  IMPROVED    - function present in both, CPU time fell by >= threshold %
  NEW         - absent (0 CPU) in baseline, present in comparison
  REMOVED     - present in baseline, absent (0 CPU) in comparison
  UNCHANGED   - present in both, change within threshold

Regressed functions are ranked by absolute CPU-time increase.
Zero-baseline and missing-function cases are handled safely.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import StackSample

logger = logging.getLogger(__name__)

REGRESSED = "REGRESSED"
IMPROVED = "IMPROVED"
UNCHANGED = "UNCHANGED"
NEW = "NEW"
REMOVED = "REMOVED"


@dataclass
class FunctionProfile:
    """Per-function CPU profile entry (self time in samples)."""

    name: str
    filename: str
    lineno: int
    cpu_time: float = 0.0          # self CPU time, in samples (sampling estimate)
    sample_count: int = 0

    @property
    def key(self) -> str:
        return f"{self.name}@{self.filename}:{self.lineno}"

    def location(self) -> str:
        return f"{self.filename}:{self.lineno}" if self.filename else "unknown"


@dataclass
class RegressionResult:
    """Outcome of comparing one function across two snapshots."""

    name: str
    filename: str
    lineno: int
    classification: str
    baseline_cpu: float
    comparison_cpu: float
    abs_delta: float
    pct_change: float | None
    location: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "filename": self.filename,
            "lineno": self.lineno,
            "location": self.location,
            "classification": self.classification,
            "baseline_cpu": self.baseline_cpu,
            "comparison_cpu": self.comparison_cpu,
            "abs_delta": self.abs_delta,
            "pct_change": self.pct_change,
        }


class RegressionDetector:
    """Detect, classify and rank CPU regressions between two snapshots."""

    def __init__(self, threshold_percent: float = 10.0):
        if threshold_percent < 0:
            raise ValueError("threshold_percent must be >= 0")
        self.threshold_percent = float(threshold_percent)

    # ------------------------------------------------------------------ #
    # Snapshot loading
    # ------------------------------------------------------------------ #
    def load_snapshot(self, path: str | Path) -> dict[str, FunctionProfile]:
        """Load a snapshot file into {func_key: FunctionProfile}.

        Supports:
          * raw-samples JSON (list of StackSample dicts, as emitted by
            ``tachyonpulse attach --output``) — self CPU time derived from
            leaf frames, with filename/lineno.
          * folded-stack text (``func_a;func_b N``) — leaf function name only,
            location reported as ``unknown``.
          * pre-aggregated profile JSON (dict of key -> profile fields).
        """
        path = Path(path)
        text = path.read_text()
        stripped = text.lstrip()

        # Pre-aggregated profile JSON: {"key": {"name":..., "cpu_time":...}, ...}
        if stripped.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Failed to parse snapshot JSON {path}: {exc}") from exc
            if isinstance(data, dict) and all(
                isinstance(v, dict) for v in data.values()
            ):
                profiles: dict[str, FunctionProfile] = {}
                for key, v in data.items():
                    profiles[key] = FunctionProfile(
                        name=v.get("name", key.split("@")[0]),
                        filename=v.get("filename", "unknown"),
                        lineno=int(v.get("lineno", 0)),
                        cpu_time=float(v.get("cpu_time", v.get("sample_count", 0))),
                        sample_count=int(v.get("sample_count", 0)),
                    )
                return profiles

        # Raw-samples JSON list: [{"pid":..,"frames":[{"file","line","name"}]}]
        if stripped.startswith("["):
            try:
                samples_raw = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Failed to parse snapshot JSON {path}: {exc}") from exc
            if isinstance(samples_raw, list):
                return self._build_profile_from_samples([
                    _raw_to_stack_sample(s) for s in samples_raw
                ])

        # Fallback: folded-stack text.
        return self._build_profile_from_folded(text)

    @staticmethod
    def _build_profile_from_samples(samples: list["StackSample"]) -> dict[str, FunctionProfile]:
        """Aggregate per-function self CPU time from leaf frames."""
        profiles: dict[str, FunctionProfile] = {}
        for s in samples:
            if not s.frames:
                continue
            leaf = s.frames[-1]  # innermost frame = self CPU time attribution
            key = f"{leaf.name}@{leaf.filename}:{leaf.lineno}"
            prof = profiles.get(key)
            if prof is None:
                prof = FunctionProfile(
                    name=leaf.name,
                    filename=leaf.filename,
                    lineno=leaf.lineno,
                )
                profiles[key] = prof
            prof.cpu_time += 1.0
            prof.sample_count += 1
        return profiles

    @staticmethod
    def _build_profile_from_folded(text: str) -> dict[str, FunctionProfile]:
        """Aggregate per-function self CPU time from folded-stack text.

        The leaf (last) function of each stack line receives the line count.
        Location information is unavailable in folded text.
        """
        profiles: dict[str, FunctionProfile] = {}
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            *parts, count_str = line.rsplit(" ", 1)
            try:
                count = int(count_str)
            except ValueError:
                continue
            frames = parts[0].split(";") if parts else []
            if not frames:
                continue
            leaf_name = frames[-1]
            key = f"{leaf_name}@<folded>:0"
            prof = profiles.get(key)
            if prof is None:
                prof = FunctionProfile(name=leaf_name, filename="<folded>", lineno=0)
                profiles[key] = prof
            prof.cpu_time += float(count)
            prof.sample_count += count
        return profiles

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #
    def detect(
        self,
        baseline: dict[str, FunctionProfile],
        comparison: dict[str, FunctionProfile],
    ) -> list[RegressionResult]:
        """Compare two profiles and return classified, ranked results."""
        results: list[RegressionResult] = []
        all_keys = set(baseline) | set(comparison)

        for key in all_keys:
            b = baseline.get(key)
            c = comparison.get(key)

            name = c.name if c else (b.name if b else key.split("@")[0])
            filename = c.filename if c else (b.filename if b else "unknown")
            lineno = c.lineno if c else (b.lineno if b else 0)
            location = f"{filename}:{lineno}" if filename and filename not in ("unknown", "<folded>") else "unknown"

            b_cpu = b.cpu_time if b else 0.0
            c_cpu = c.cpu_time if c else 0.0
            abs_delta = c_cpu - b_cpu

            if b_cpu == 0.0 and c_cpu > 0.0:
                classification = NEW
                pct_change = None  # no meaningful baseline
            elif b_cpu > 0.0 and c_cpu == 0.0:
                classification = REMOVED
                pct_change = -100.0
            elif b_cpu == 0.0 and c_cpu == 0.0:
                classification = UNCHANGED
                pct_change = 0.0
            else:
                pct_change = (abs_delta / b_cpu) * 100.0
                if pct_change >= self.threshold_percent:
                    classification = REGRESSED
                elif pct_change <= -self.threshold_percent:
                    classification = IMPROVED
                else:
                    classification = UNCHANGED

            results.append(RegressionResult(
                name=name,
                filename=filename,
                lineno=lineno,
                classification=classification,
                baseline_cpu=b_cpu,
                comparison_cpu=c_cpu,
                abs_delta=abs_delta,
                pct_change=pct_change,
                location=location,
            ))

        # Rank regressed functions by absolute CPU increase (descending),
        # then keep a stable deterministic order for the rest.
        regressed = [r for r in results if r.classification == REGRESSED]
        regressed.sort(key=lambda r: (-r.abs_delta, r.name))
        others = [r for r in results if r.classification != REGRESSED]
        others.sort(key=lambda r: r.name)
        return regressed + others


def _raw_to_stack_sample(raw: dict) -> "StackSample":
    from tachyonpulse.sampler.engine import RawFrame, StackSample

    frames = [
        RawFrame(
            filename=fr.get("file", fr.get("filename", "unknown")),
            lineno=int(fr.get("line", fr.get("lineno", 0))),
            name=fr.get("name", "<unknown>"),
        )
        for fr in raw.get("frames", [])
    ]
    return StackSample(
        pid=int(raw.get("pid", 0)),
        tid=int(raw.get("tid", 0)),
        timestamp=float(raw.get("ts", raw.get("timestamp", 0.0))),
        frames=frames,
    )


def detect_from_files(
    baseline_path: str | Path,
    comparison_path: str | Path,
    threshold_percent: float = 10.0,
) -> list[RegressionResult]:
    """Convenience: load two snapshots and detect regressions."""
    detector = RegressionDetector(threshold_percent=threshold_percent)
    baseline = detector.load_snapshot(baseline_path)
    comparison = detector.load_snapshot(comparison_path)
    return detector.detect(baseline, comparison)
