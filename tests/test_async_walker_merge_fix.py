"""
tests/test_async_walker_merge_fix.py
-------------------------------------
Regression tests for the merge_async_stacks logic fix:
  - Suspended-loop samples (overlap==0) SHOULD be augmented with chain frames.
  - Active samples (overlap>0) should NOT be duplicated.
"""

from __future__ import annotations

import pytest

from tachyonpulse.sampler.async_walker import merge_async_stacks
from tachyonpulse.sampler.engine import RawFrame, StackSample

LOOP_FRAME = RawFrame("[loop]", 0, "_run_once")
OUTER_FRAME = RawFrame("app.py", 10, "_outer")
MIDDLE_FRAME = RawFrame("app.py", 20, "_middle")
LEAF_FRAME = RawFrame("app.py", 30, "_leaf")

CHAIN = [OUTER_FRAME, MIDDLE_FRAME, LEAF_FRAME]


def _make_sample(frames: list[RawFrame]) -> StackSample:
    return StackSample(pid=1, tid=1, timestamp=0.0, frames=list(frames))


class TestMergeAsyncStacksFixed:
    def test_suspended_loop_sample_gets_augmented(self):
        """
        A sample whose only frame is _run_once (overlap==0, is_loop_idle==True)
        MUST be augmented with the coroutine chain.
        """
        sample = _make_sample([LOOP_FRAME])
        result = merge_async_stacks(1, [sample], chains=[CHAIN])

        assert len(result) == 1
        names = [f.name for f in result[0].frames]
        assert "_run_once" in names
        assert "_outer" in names
        assert "_middle" in names
        assert "_leaf" in names

    def test_active_sample_not_duplicated(self):
        """
        A sample that already contains chain frames (overlap>0) must be
        returned unchanged — no duplicate chain frames appended.
        """
        sample = _make_sample([OUTER_FRAME, MIDDLE_FRAME, LEAF_FRAME])
        result = merge_async_stacks(1, [sample], chains=[CHAIN])

        assert len(result) == 1
        # Exactly the original frames — no extras
        assert result[0].frames == sample.frames
        assert result[0] is sample   # object identity preserved

    def test_non_loop_sample_without_overlap_not_augmented(self):
        """
        A sample that is NOT in event-loop idle machinery and has no overlap
        with any chain should be returned unchanged.
        """
        user_frame = RawFrame("user.py", 1, "my_function")
        sample = _make_sample([user_frame])
        result = merge_async_stacks(1, [sample], chains=[CHAIN])

        assert len(result) == 1
        assert result[0] is sample

    def test_empty_chains_passthrough(self):
        sample = _make_sample([LOOP_FRAME])
        result = merge_async_stacks(1, [sample], chains=[])
        assert result == [sample]
        assert result[0] is sample

    def test_empty_samples(self):
        result = merge_async_stacks(1, [], chains=[CHAIN])
        assert result == []

    def test_frames_order_preserved_after_augmentation(self):
        """Loop frame stays first; chain frames appended at the end."""
        sample = _make_sample([LOOP_FRAME])
        result = merge_async_stacks(1, [sample], chains=[CHAIN])

        names = [f.name for f in result[0].frames]
        assert names[0] == "_run_once"
        # Chain frames appear in order after the loop frame
        chain_names = names[1:]
        assert chain_names == ["_outer", "_middle", "_leaf"]
