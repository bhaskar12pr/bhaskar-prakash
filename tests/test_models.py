"""Reference models."""

import numpy as np

from python_for_soc_verification.models import FifoModel, fir_reference


def test_fifo_model_overflow_underflow():
    m = FifoModel(depth=2)
    assert m.clock(False, 0, True) == (False, False, None)      # underflow ignored
    assert m.clock(True, 1, False)[0] and m.clock(True, 2, False)[0]
    assert m.full and m.clock(True, 3, False)[0] is False        # overflow dropped
    assert m.clock(True, 4, True) == (False, True, 1)            # full: read only
    assert list(m.q) == [2]


def test_fifo_model_simultaneous():
    m = FifoModel(depth=4)
    m.clock(True, 7, False)
    assert m.clock(True, 8, True) == (True, True, 7)
    assert m.count == 1 and m.head == 8


def test_fir_reference_impulse_and_wrap():
    np.testing.assert_array_equal(fir_reference([1, 0, 0, 0, 0], [1, 3, 3, 1], 18), [1, 3, 3, 1, 0])
    # 4-bit output wraps: 8 -> -8
    assert fir_reference([8], [1, 0, 0, 0], 4)[0] == -8
