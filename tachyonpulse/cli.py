"""TachyonPulse CLI — entry point: `tachyonpulse`"""

import os
import json
import sys
import time
from pathlib import Path

import click
from rich.console import Console
from rich.live import Live
from rich.table import Table

from tachyonpulse.sampler.engine import (
    MemSample,
    ProcMemSampler,
    SignalSampler,
    StackSample,
    TachyonSampler,
)

console = Console()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _render_table(samples: list[StackSample], mem: MemSample | None) -> Table:
    t = Table(title="TachyonPulse — live stacks", expand=True)
    t.add_column("TID", style="cyan", no_wrap=True)
    t.add_column("Depth")
    t.add_column("Top frame", style="green")
    if mem:
        t.title += f"  RSS {mem.rss_kb // 1024} MB  PSS {mem.pss_kb // 1024} MB"
    for s in samples:
        top = s.frames[-1] if s.frames else None
        top_str = f"{top.name}  {Path(top.filename).resolve().name}:{top.lineno}" if top else "—"
        t.add_row(str(s.tid), str(len(s.frames)), top_str)
    return t


def _samples_to_json(all_samples: list[StackSample]) -> list[dict]:
    out = []
    for s in all_samples:
        out.append({
            "pid": s.pid,
            "tid": s.tid,
            "ts": s.timestamp,
            "frames": [
                {"file": f.filename, "line": f.lineno, "name": f.name}
                for f in s.frames
            ],
        })
    return out


def _safe_path(p: str) -> Path:
    """Resolve path and ensure it stays within cwd."""
    resolved = Path(p).resolve()
    cwd = Path.cwd().resolve()
    if not str(resolved).startswith(str(cwd) + os.sep):
        raise click.BadParameter(
            f"Path '{resolved}' must be within the current directory."
        )
    return resolved


@click.group()
def main() -> None:
    """Zero-overhead live profiler — attach to any running Python process."""


@main.command()
@click.argument("pid", type=int)
@click.option("--duration", "-d", default=10.0, type=float, show_default=True,
              help="Sampling duration in seconds.")
@click.option("--hz", default=100, show_default=True,
              help="Samples per second.")
@click.option("--async-aware", "async_aware", is_flag=True, default=False,
              help="Also walk asyncio coroutine chains (requires async_walker).")
@click.option("--in-process", "in_process", is_flag=True, default=False,
              help="Use TachyonSampler (sys.monitoring) — only valid when "
                   "TachyonPulse is imported inside the target process.")
@click.option("--sync-aware", "sync_aware", is_flag=True, default=False,
              help="Also include current-process OS thread stacks "
                   "(requires --in-process; sync_walker).")
@click.option("--output", "-o", default=None,
              help="Write raw samples as JSON to this file.")
@click.option("--live/--no-live", default=True, show_default=True,
              help="Render live table in terminal.")
def attach(pid: int, duration: float, hz: int, async_aware: bool,
           in_process: bool, output: str | None, live: bool, sync_aware: bool
           ) -> None:
    """Attach to PID and capture raw stack traces."""

    console.print(f"[bold]Attaching to PID {pid}[/bold]  "
                  f"duration={duration}s  hz={hz}  "
                  f"async_aware={async_aware}  in_process={in_process}")

    mem_sampler = ProcMemSampler(pid)
    all_samples: list[StackSample] = []

    if in_process:
        # ---- TachyonSampler (sys.monitoring, same process) -----------------
        sampler = TachyonSampler(hz=hz)
        with sampler:
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline:
                time.sleep(0.5)
                batch = sampler.drain()
                all_samples.extend(batch)
                if live and batch:
                    mem = mem_sampler.sample()
                    console.print(_render_table(batch[-20:], mem))
    else:
        # ---- SignalSampler (/proc, external) --------------------------------
        try:
            sampler = SignalSampler(pid=pid, hz=hz)
        except ProcessLookupError as exc:
            console.print(f"[red]{exc}[/red]")
            sys.exit(1)

        if live:
            with Live(console=console, refresh_per_second=4) as live_ctx:
                for batch in sampler.sample(duration):
                    all_samples.extend(batch)
                    mem = mem_sampler.sample()
                    live_ctx.update(_render_table(batch, mem))
        else:
            for batch in sampler.sample(duration):
                all_samples.extend(batch)

    if async_aware:
        try:
            from tachyonpulse.sampler.async_walker import merge_async_stacks
            all_samples = merge_async_stacks(pid, all_samples)
        except ImportError:
            console.print("[yellow]async_walker not available — skipping.[/yellow]")

    if sync_aware:
        if not in_process:
            console.print("[yellow]--sync-aware requires --in-process; skipping.[/yellow]")
        else:
            try:
                from tachyonpulse.sampler.sync_walker import (
                    combine_stacks,
                    walk_sync_stacks,
                )
                all_samples = combine_stacks(all_samples, walk_sync_stacks())
            except Exception as exc:  # pragma: no cover - defensive CLI path
                console.print(f"[yellow]sync walker unavailable: {exc}[/yellow]")

    console.print(f"\n[bold green]Captured {len(all_samples)} stack samples.[/bold green]")

    if output:
        out_path = _safe_path(output)
        out_path.write_text(json.dumps(_samples_to_json(all_samples), indent=2))
        console.print(f"Saved → [cyan]{out_path}[/cyan]")


@main.command()
@click.argument("pid", type=int)
@click.option("--output", "-o", required=True, help="Output .folded file path.")
@click.option("--duration", "-d", default=10.0, type=float, show_default=True)
@click.option("--hz", default=100, show_default=True)
def snapshot(pid: int, output: str, duration: float, hz: int) -> None:
    """Capture a folded-stack snapshot for flamegraph diffing."""
    from tachyonpulse.diff.compiler import fold_samples

    try:
        sampler = SignalSampler(pid=pid, hz=hz)
    except ProcessLookupError as exc:
        console.print(f"[red]{exc}[/red]")
        sys.exit(1)

    all_samples: list[StackSample] = []
    with console.status(f"Snapshotting PID {pid} for {duration}s…"):
        for batch in sampler.sample(duration):
            all_samples.extend(batch)

    folded = fold_samples(all_samples)
    out_path = _safe_path(output)
    out_path.write_text(folded)
    console.print(f"[green]Snapshot saved → {out_path}[/green]  "
                  f"({len(all_samples)} samples)")


@main.command("diff")
@click.argument("before", type=click.Path(exists=True, resolve_path=True, readable=True))
@click.argument("after", type=click.Path(exists=True, resolve_path=True, readable=True))
@click.option("--threshold", "-t", default=10.0, type=float, show_default=True,
              help="Percent CPU change required to classify REGRESSED/IMPROVED.")
@click.option("--format", "fmt", default="json", show_default=True,
              type=click.Choice(["table", "json"], case_sensitive=False),
              help="Output format: human-readable table or JSON.")
@click.option("--export", "-o", default=None,
              help="Write JSON regression report to this file path.")
def diff_cmd(before: str, after: str, threshold: float, fmt: str, export: str | None) -> None:
    """Diff two profiling snapshots and report CPU regressions.

    Accepts folded-stack text (``snapshot`` command output) or raw-samples
    JSON (``attach --output``).  Self CPU time is derived from sample counts
    (sampling estimate), distinct from wall-clock time.
    """
    from tachyonpulse.diff.regression_detector import detect_from_files
    from tachyonpulse.diff.diff_report import (
        build_summary,
        export_json,
        render_terminal_report,
    )

    before_path = Path(before).resolve()
    after_path = Path(after).resolve()
    cwd = Path.cwd().resolve()

    for p in (before_path, after_path):
        if not str(p).startswith(str(cwd) + os.sep) and p != cwd:
            raise click.BadParameter(f"Path '{p}' must be within the current directory.")

    results = detect_from_files(before_path, after_path, threshold_percent=threshold)

    if fmt == "json" or export:
        payload = {
            "baseline": str(before_path),
            "comparison": str(after_path),
            "threshold_percent": threshold,
            **build_summary(results),
        }
        out_text = json.dumps(payload, indent=2)
        if export:
            out_path = _safe_path(export)
            out_path.write_text(out_text)
            console.print(f"[green]Regression report saved → {out_path}[/green]")
        if fmt == "json":
            console.print(out_text, soft_wrap=True, no_wrap=True, markup=False)
    else:
        render_terminal_report(results, threshold_percent=threshold)


@main.command()
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True)
def serve(host: str, port: int) -> None:
    """Start the APM WebSocket server."""
    import uvicorn
    from tachyonpulse.server import app as ws_app
    if host not in ("127.0.0.1", "localhost", "::1"):
        console.print(f"[yellow]Warning: binding to non-loopback host {host}[/yellow]")
    console.print(f"Starting server on {host}:{port}")
    uvicorn.run(ws_app, host=host, port=port)


@main.command()
@click.argument("health_url")
@click.option("--pid", required=True, type=int)
@click.option("--interval", default=5, show_default=True,
              help="Health-check poll interval in seconds.")
def watch(health_url: str, pid: int, interval: int) -> None:
    """Poll a health endpoint and auto-dump on timeout."""
    from tachyonpulse.dump.hung_process import HungProcessWatcher
    watcher = HungProcessWatcher(health_url=health_url, pid=pid,
                                 interval=interval)
    watcher.run()
