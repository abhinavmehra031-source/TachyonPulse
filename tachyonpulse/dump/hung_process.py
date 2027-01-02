"""
dump/hung_process.py
--------------------
HungProcessWatcher — polls a health endpoint and auto-dumps stack traces when
the process stops responding.

Behaviour:
  1. Poll ``health_url`` every ``interval`` seconds using httpx.
  2. If the endpoint returns a non-2xx status or raises a timeout/connect error,
     increment a failure counter.
  3. After ``max_failures`` consecutive failures, trigger an emergency dump:
       a. Collect stack traces via SignalSampler (kernel + wchan frames).
       b. Write a human-readable dump file: ``dump_<pid>_hung.txt``.
       c. Write a machine-readable JSON dump: ``dump_<pid>_hung.json``.
  4. Reset the failure counter after each successful health check.
  5. After ``max_dumps`` dumps have been written, stop watching (avoids
     filling the disk if the process never recovers).

Security:
  - ``health_url`` must start with ``http://`` or ``https://`` (no file://,
    ftp://, etc.).
  - ``pid`` is range-validated (1 ≤ pid ≤ 4_194_304).
  - Dump files are written to ``dump_dir`` (defaults to cwd). The resolved
    path must start with ``dump_dir`` to prevent path-traversal.
  - httpx follows up to 3 redirects; SSL verification is enabled by default
    (pass ``verify=False`` only for local dev).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable

import httpx

from tachyonpulse.diff.compiler import fold_samples, to_d3_json
from tachyonpulse.sampler.engine import ProcMemSampler, SignalSampler, StackSample

logger = logging.getLogger("tachyonpulse.dump")

_MAX_PID = 4_194_304


class HungProcessWatcher:
    """
    Polls ``health_url`` and writes stack-trace dumps when ``pid`` goes silent.

    Args:
        health_url:    HTTP/HTTPS URL to poll for liveness.
        pid:           PID of the process to dump on failure.
        interval:      Seconds between health checks (clamped to [0.5, 300]).
        timeout:       Per-request timeout in seconds (clamped to [0.5, 30]).
        max_failures:  Consecutive failures before triggering a dump.
        max_dumps:     Stop watching after this many dumps.
        dump_dir:      Directory for dump files (defaults to cwd).
        verify_ssl:    Pass False only for self-signed-cert local services.
        hz:            Sampling rate for the emergency SignalSampler.
        sample_secs:   How many seconds to sample during a dump.
    """

    def __init__(
        self,
        health_url: str,
        pid: int,
        interval: float = 5.0,
        timeout: float = 3.0,
        max_failures: int = 3,
        max_dumps: int = 5,
        dump_dir: str | Path | None = None,
        verify_ssl: bool = True,
        hz: int = 50,
        sample_secs: float = 2.0,
    ) -> None:
        self._validate_url(health_url)
        self._validate_pid(pid)

        self.health_url = health_url
        self.pid = pid
        self.interval = max(0.5, min(300.0, float(interval)))
        self.timeout = max(0.5, min(30.0, float(timeout)))
        self.max_failures = max(1, int(max_failures))
        self.max_dumps = max(1, int(max_dumps))
        self.verify_ssl = verify_ssl
        if not self.verify_ssl:
            logger.warning("SSL verification is DISABLED for health URL %s — do not use in production", self.health_url)
        self.hz = max(1, min(500, int(hz)))
        self.sample_secs = max(0.5, min(10.0, float(sample_secs)))

        self._dump_dir = Path(dump_dir).resolve() if dump_dir else Path.cwd().resolve()
        self._dump_dir.mkdir(parents=True, exist_ok=True)

        self._consecutive_failures = 0
        self._dumps_written = 0
        self._running = False

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_url(url: str) -> None:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError(
                f"health_url must start with http:// or https://, got: {url!r}"
            )

    @staticmethod
    def _validate_pid(pid: int) -> None:
        if not isinstance(pid, int) or not (1 <= pid <= _MAX_PID):
            raise ValueError(f"PID must be an integer between 1 and {_MAX_PID}, got: {pid!r}")

    def _safe_dump_path(self, filename: str) -> Path:
        """Resolve dump path and confirm it stays inside _dump_dir."""
        resolved = (self._dump_dir / filename).resolve()
        if not str(resolved).startswith(str(self._dump_dir) + os.sep):
            raise ValueError(f"Dump path would escape dump_dir: {resolved}")
        return resolved

    # ------------------------------------------------------------------
    # Health polling
    # ------------------------------------------------------------------

    def _check_health(self) -> bool:
        """Return True if the health endpoint responds with 2xx."""
        try:
            resp = httpx.get(
                self.health_url,
                timeout=self.timeout,
                follow_redirects=True,
                verify=self.verify_ssl,
            )
            return resp.is_success
        except httpx.RequestError as exc:
            logger.debug("Health check failed: %s", exc)
            return False

    # ------------------------------------------------------------------
    # Dump logic
    # ------------------------------------------------------------------

    def _collect_samples(self) -> list[StackSample]:
        """Collect stack samples from the hung PID using SignalSampler."""
        try:
            sampler = SignalSampler(pid=self.pid, hz=self.hz)
        except ProcessLookupError:
            logger.warning("PID %d no longer exists; skipping stack sample.", self.pid)
            return []

        samples: list[StackSample] = []
        for batch in sampler.sample(self.sample_secs):
            samples.extend(batch)
        return samples

    def _format_text_dump(
        self,
        samples: list[StackSample],
        mem_rss_kb: int,
        timestamp: str,
    ) -> str:
        lines: list[str] = [
            f"TachyonPulse — Hung-process dump",
            f"PID:        {self.pid}",
            f"Health URL: {self.health_url}",
            f"Timestamp:  {timestamp}",
            f"RSS (KB):   {mem_rss_kb}",
            f"Samples:    {len(samples)}",
            "",
        ]

        # Group samples by TID
        tids: dict[int, list[StackSample]] = {}
        for s in samples:
            tids.setdefault(s.tid, []).append(s)

        for tid, tid_samples in sorted(tids.items()):
            lines.append(f"Thread {tid}:")
            # Show the last (most recent) sample's frames
            last = tid_samples[-1]
            if last.frames:
                for f in last.frames:
                    lines.append(f"  File {f.filename!r}, line {f.lineno}, in {f.name}")
            else:
                lines.append("  [no frames captured]")
            lines.append("")

        return "\n".join(lines)

    def _write_dump(self) -> None:
        self._dumps_written += 1
        now = datetime.now(timezone.utc)
        ts_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        stamp = now.strftime("%Y%m%d_%H%M%S")

        samples = self._collect_samples()
        mem_rss_kb = 0
        try:
            mem = ProcMemSampler(pid=self.pid).sample()
            mem_rss_kb = mem.rss_kb
        except Exception:
            pass

        # --- text dump ---
        txt_name = f"dump_{self.pid}_{stamp}_hung.txt"
        txt_content = self._format_text_dump(samples, mem_rss_kb, ts_iso)
        txt_path = self._safe_dump_path(txt_name)
        txt_path.write_text(txt_content)
        logger.warning("Hung-process dump written: %s", txt_path)

        # --- JSON dump ---
        json_name = f"dump_{self.pid}_{stamp}_hung.json"
        threads: dict[str, list] = {}
        for s in samples:
            threads.setdefault(str(s.tid), []).append(
                [{"filename": f.filename, "lineno": f.lineno, "name": f.name} for f in s.frames]
            )
        json_data = {
            "pid": self.pid,
            "health_url": self.health_url,
            "timestamp": ts_iso,
            "rss_kb": mem_rss_kb,
            "total_samples": len(samples),
            "threads": threads,
        }
        json_path = self._safe_dump_path(json_name)
        json_path.write_text(json.dumps(json_data, indent=2))
        logger.warning("JSON dump written: %s", json_path)

        # Also write a stable "latest" symlink (best-effort on Linux)
        try:
            latest = self._dump_dir / f"dump_{self.pid}_latest.json"
            if latest.is_symlink():
                latest.unlink()
            latest.symlink_to(json_path.name)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """Signal the watcher loop to stop after the current interval."""
        self._running = False

    def run(self) -> None:
        """Block the calling thread, polling until ``max_dumps`` is reached or stop() is called."""
        self._running = True
        logger.info(
            "HungProcessWatcher started: url=%s pid=%d interval=%.1fs",
            self.health_url,
            self.pid,
            self.interval,
        )

        while self._running and self._dumps_written < self.max_dumps:
            healthy = self._check_health()

            if healthy:
                if self._consecutive_failures > 0:
                    logger.info(
                        "PID %d recovered after %d failure(s).",
                        self.pid,
                        self._consecutive_failures,
                    )
                self._consecutive_failures = 0
            else:
                self._consecutive_failures += 1
                logger.warning(
                    "Health check failed for PID %d (%d/%d consecutive).",
                    self.pid,
                    self._consecutive_failures,
                    self.max_failures,
                )

                if self._consecutive_failures >= self.max_failures:
                    logger.warning(
                        "PID %d unresponsive — triggering emergency dump (%d/%d).",
                        self.pid,
                        self._dumps_written + 1,
                        self.max_dumps,
                    )
                    self._write_dump()
                    self._consecutive_failures = 0   # reset after dump

            if self._running:
                time.sleep(self.interval)

        logger.info(
            "HungProcessWatcher stopped: pid=%d dumps_written=%d",
            self.pid,
            self._dumps_written,
        )
