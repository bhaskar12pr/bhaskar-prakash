"""Golden reference models used by the scoreboards."""

from __future__ import annotations

from collections import deque
from typing import Sequence

import numpy as np


class FifoModel:
    """Cycle-level model of rtl/sync_fifo.v (first-word-fall-through)."""

    def __init__(self, depth: int):
        self.depth = depth
        self.q: deque[int] = deque()

    @property
    def count(self) -> int:
        return len(self.q)

    @property
    def full(self) -> bool:
        return len(self.q) == self.depth

    @property
    def empty(self) -> bool:
        return not self.q

    @property
    def head(self) -> int | None:
        return self.q[0] if self.q else None

    def clock(self, wr_en: bool, wr_data: int, rd_en: bool) -> tuple[bool, bool, int | None]:
        """Apply one clock edge. Returns (write_accepted, read_accepted, popped_value)."""
        do_wr = wr_en and not self.full
        do_rd = rd_en and not self.empty
        popped = self.q.popleft() if do_rd else None
        if do_wr:
            self.q.append(wr_data)
        return do_wr, do_rd, popped


def fir_reference(samples: Sequence[int], coeffs: Sequence[int], out_width: int) -> np.ndarray:
    """Bit-accurate model of rtl/fir_filter.v: causal convolution with zero
    initial state, wrapped to a signed ``out_width``-bit result."""
    x = np.asarray(samples, dtype=np.int64)
    y = np.convolve(x, np.asarray(coeffs, dtype=np.int64))[: len(x)]
    mod = 1 << out_width
    y = np.mod(y, mod)
    return np.where(y >= mod >> 1, y - mod, y)
