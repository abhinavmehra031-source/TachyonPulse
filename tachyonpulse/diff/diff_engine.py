"""Differential comparison engine for profiling snapshots."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .snapshot_normalizer import normalize_snapshot


def _key(rec: dict) -> tuple:
    return (rec.get("function", ""), rec.get("filename", ""), rec.get("lineno", 0))


def _aggregate(snapshot) -> dict[tuple, dict]:
    records = normalize_snapshot(snapshot)
    agg: dict[tuple, dict] = defaultdict(lambda: {"cpu_time": 0, "stacks": set()})
    for rec in records:
        k = _key(rec)
        agg[k]["cpu_time"] += 1
        if rec.get("stack"):
            agg[k]["stacks"].add(rec["stack"])
    out = {}
    for k, v in agg.items():
        out[k] = {
            "function": k[0],
            "filename": k[1],
            "lineno": k[2],
            "cpu_time": v["cpu_time"],
            "stacks": sorted(v["stacks"]),
        }
    return out


def compare_snapshots(snapshot_a, snapshot_b) -> dict[str, Any]:
    a = _aggregate(snapshot_a)
    b = _aggregate(snapshot_b)

    all_keys = set(a) | set(b)
    regressed = []
    improved = []
    unchanged = []
    new = []
    removed = []

    for k in all_keys:
        before = a.get(k, {}).get("cpu_time", 0)
        after = b.get(k, {}).get("cpu_time", 0)
        diff = after - before
        if before == 0 and after > 0:
            pct = None
        elif before == 0:
            pct = 0.0
        else:
            pct = (diff / before) * 100.0
        entry = {
            "function": k[0],
            "filename": k[1],
            "lineno": k[2],
            "cpu_time_before": before,
            "cpu_time_after": after,
            "cpu_difference": diff,
            "percent_change": (round(pct, 2) if pct is not None else None),
            "stacks": (b.get(k) or a.get(k) or {}).get("stacks", []),
        }
        if k not in a:
            new.append(entry)
        elif k not in b:
            removed.append(entry)
        elif diff > 0:
            regressed.append(entry)
        elif diff < 0:
            improved.append(entry)
        else:
            unchanged.append(entry)

    regressed.sort(key=lambda x: -x["cpu_difference"])
    improved.sort(key=lambda x: x["cpu_difference"])
    new.sort(key=lambda x: -x["cpu_time_after"])
    removed.sort(key=lambda x: -x["cpu_time_before"])

    return {
        "regressed": regressed,
        "improved": improved,
        "unchanged": unchanged,
        "new": new,
        "removed": removed,
        "summary": {
            "total_before": sum(v["cpu_time"] for v in a.values()),
            "total_after": sum(v["cpu_time"] for v in b.values()),
            "regressed_count": len(regressed),
            "improved_count": len(improved),
            "unchanged_count": len(unchanged),
            "new_count": len(new),
            "removed_count": len(removed),
        },
    }
