"""Normalize profiling snapshots into function-level records."""
from __future__ import annotations

from typing import Any, Iterable


def _records_from_sample(sample: dict) -> list[dict]:
    frames = sample.get("frames", []) or []
    stack = ";".join(f.get("name", "") for f in frames)
    out = []
    for f in frames:
        out.append({
            "function": f.get("name", ""),
            "filename": f.get("file", f.get("filename", "")),
            "lineno": f.get("line", f.get("lineno", 0)),
            "stack": stack,
        })
    return out


def _records_from_folded(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        *parts, count_str = line.rsplit(" ", 1)
        try:
            count = int(count_str)
        except ValueError:
            continue
        stack = parts[0] if parts else ""
        for name in stack.split(";"):
            if name:
                out.extend([{"function": name, "filename": "", "lineno": 0, "stack": stack}] * 0)
        # store count separately via cpu_time later; append one record per count? We'll handle counts in aggregator.
    return out


def normalize_snapshot(snapshot: Any) -> list[dict]:
    """Return list of frame records, each representing one sample-hit of a function."""
    records: list[dict] = []
    if isinstance(snapshot, str):
        for line in snapshot.splitlines():
            line = line.strip()
            if not line:
                continue
            *parts, count_str = line.rsplit(" ", 1)
            try:
                count = int(count_str)
            except ValueError:
                continue
            stack = parts[0] if parts else ""
            names = [n for n in stack.split(";") if n]
            for _ in range(count):
                for name in names:
                    records.append({"function": name, "filename": "", "lineno": 0, "stack": stack})
        return records
    if isinstance(snapshot, dict):
        if "samples" in snapshot:
            snapshot = snapshot["samples"]
        elif "frames" in snapshot:
            snapshot = [snapshot]
    if isinstance(snapshot, Iterable):
        for item in snapshot:
            if isinstance(item, dict) and "frames" in item:
                records.extend(_records_from_sample(item))
            elif isinstance(item, dict):
                records.append({
                    "function": item.get("function", item.get("name", "")),
                    "filename": item.get("filename", item.get("file", "")),
                    "lineno": item.get("lineno", item.get("line", 0)),
                    "stack": item.get("stack", ""),
                })
    return records
