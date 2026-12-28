"""
tachyonpulse/diff/diff_report.py
--------------------------------
Readable terminal regression reports and JSON export for differential
CPU analysis results produced by RegressionDetector.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from rich.console import Console
from rich.table import Table

from tachyonpulse.diff.regression_detector import (
    REGRESSED,
    IMPROVED,
    NEW,
    REMOVED,
    UNCHANGED,
    RegressionResult,
)

console = Console()

CLASSIFICATION_STYLE = {
    REGRESSED: "red",
    IMPROVED: "green",
    NEW: "yellow",
    REMOVED: "magenta",
    UNCHANGED: "dim",
}


def render_terminal_report(
    results: Iterable[RegressionResult],
    threshold_percent: float,
    title: str = "TachyonPulse — CPU Regression Report",
) -> None:
    """Print a readable terminal regression report."""
    results = list(results)
    table = Table(title=title, expand=True)
    table.add_column("Classification", style="bold", no_wrap=True)
    table.add_column("Function", style="cyan", no_wrap=True)
    table.add_column("Location", style="magenta")
    table.add_column("Baseline CPU", justify="right")
    table.add_column("Comparison CPU", justify="right")
    table.add_column("Abs Δ", justify="right")
    table.add_column("Δ %", justify="right")

    regressed = [r for r in results if r.classification == REGRESSED]
    total_cpu_delta = sum(r.abs_delta for r in regressed)

    for r in results:
        style = CLASSIFICATION_STYLE.get(r.classification, "white")
        pct = (
            f"{r.pct_change:+.1f}%"
            if r.pct_change is not None
            else ("new" if r.classification == NEW else "—")
        )
        table.add_row(
            f"[{style}]{r.classification}[/{style}]",
            r.name,
            r.location,
            f"{r.baseline_cpu:.2f}",
            f"{r.comparison_cpu:.2f}",
            f"{r.abs_delta:+.2f}",
            pct,
        )

    console.print(table)
    console.print(
        f"\n[bold]Regressed functions:[/bold] {len(regressed)}  "
        f"[bold]Total CPU increase:[/bold] {total_cpu_delta:+.2f} samples  "
        f"[bold]threshold:[/bold] {threshold_percent}%"
    )


def export_json(
    results: Iterable[RegressionResult],
    threshold_percent: float,
    path: str | Path,
) -> Path:
    """Export regression results to a JSON file and return the path."""
    path = Path(path)
    payload = {
        "threshold_percent": threshold_percent,
        "regressed_count": sum(1 for r in results if r.classification == "REGRESSED"),
        "total_cpu_increase": sum(
            r.abs_delta for r in results if r.classification == "REGRESSED"
        ),
        "results": [r.to_dict() for r in results],
    }
    path.write_text(json.dumps(payload, indent=2))
    return path


def build_summary(results: Iterable[RegressionResult]) -> dict:
    """Return a small summary dict of the comparison."""
    results = list(results)
    by_class: dict[str, int] = {}
    regressed_list = []
    improved_list = []
    for r in results:
        by_class[r.classification] = by_class.get(r.classification, 0) + 1
        if r.classification == REGRESSED:
            regressed_list.append(r.to_dict())
        elif r.classification == IMPROVED:
            improved_list.append(r.to_dict())
    return {
        "total_functions": len(results),
        "by_classification": by_class,
        "regressions": regressed_list,
        "improvements": improved_list,
        "regressed": regressed_list,
        "results": [r.to_dict() for r in results],
    }
