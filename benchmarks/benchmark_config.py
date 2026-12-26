"""Reproducible benchmark configuration for TachyonPulse load tests."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BenchmarkConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    concurrency: int = 50
    duration_seconds: float = 10.0
    warmup_seconds: float = 2.0
    repetitions: int = 5
    endpoints: tuple[str, ...] = ("/sync", "/async")


CONFIG = BenchmarkConfig()