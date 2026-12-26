"""
diff/compiler.py
----------------
Fold StackSamples into the standard "func_a;func_b;func_c N" format,
diff two folded snapshots, and serialise to d3-flame-graph JSON.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tachyonpulse.sampler.engine import StackSample

logger = logging.getLogger(__name__)


def fold_samples(samples: list[StackSample]) -> str:
    """Convert StackSamples → folded-stack text (one line per unique stack)."""
    counts: Counter[str] = Counter()
    for s in samples:
        stack = ";".join(f.name for f in s.frames) if s.frames else "[empty]"
        counts[stack] += 1
    return "\n".join(f"{stack} {count}" for stack, count in counts.items())


def _parse_folded(text: str) -> dict[str, int]:
    result: dict[str, int] = {}
    skipped = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        *parts, count = line.rsplit(" ", 1)
        try:
            stack_key = parts[0] if parts else ""
            if not stack_key:
                continue
            result[stack_key] = result.get(stack_key, 0) + int(count)
        except (ValueError, IndexError):
            skipped += 1
    if skipped:
        logger.debug("_parse_folded skipped %d malformed line(s)", skipped)
    return result


def diff_folded(before: str, after: str) -> dict:
    """
    Diff two folded-stack snapshots.
    Returns {"regressions": [...], "improvements": [...]} sorted by delta.
    """
    b = _parse_folded(before)
    a = _parse_folded(after)
    all_stacks = set(b) | set(a)

    regressions = []
    improvements = []
    for stack in all_stacks:
        delta = a.get(stack, 0) - b.get(stack, 0)
        entry = {"stack": stack, "before": b.get(stack, 0),
                 "after": a.get(stack, 0), "delta": delta}
        if delta > 0:
            regressions.append(entry)
        elif delta < 0:
            improvements.append(entry)

    regressions.sort(key=lambda x: -x["delta"])
    improvements.sort(key=lambda x: x["delta"])
    return {"regressions": regressions, "improvements": improvements}


def to_d3_json(folded: str) -> dict:
    """Convert folded-stack text to d3-flame-graph hierarchical JSON."""
    # Build tree with dict index per node to avoid O(N*D*W) linear child scans
    NodeDict = dict  # {name, value, children: list, _idx: dict[name->child]}

    def _make_node(name: str, value: int) -> dict:
        return {"name": name, "value": value, "children": [], "_idx": {}}

    root = _make_node("root", 0)

    for line in folded.splitlines():
        line = line.strip()
        if not line:
            continue
        *parts, count_str = line.rsplit(" ", 1)
        try:
            count = int(count_str)
        except ValueError:
            continue
        frames = parts[0].split(";") if parts else []

        node = root
        node["value"] += count
        for frame in frames:
            if frame in node["_idx"]:
                child = node["_idx"][frame]
                child["value"] += count
            else:
                child = _make_node(frame, count)
                node["children"].append(child)
                node["_idx"][frame] = child
            node = child

    # Strip internal _idx keys before returning
    def _clean(n: dict) -> dict:
        return {"name": n["name"], "value": n["value"],
                "children": [_clean(c) for c in n["children"]]}

    return _clean(root)
