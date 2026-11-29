"""cocotb testbench for rtl/fir_filter.v against a numpy reference model.

Coefficients are read from the DUT parameters, so the same tests run for
every parameter set pytest builds.
"""

import random

import cocotb
import numpy as np
from cocotb.triggers import FallingEdge

from common import start_clock_and_reset
from python_for_soc_verification.models import fir_reference


def config(dut):
    coeffs = [_signed(int(getattr(dut, f"C{i}").value), int(dut.COEF_W.value)) for i in range(4)]
    return coeffs, int(dut.IN_W.value), int(dut.OUT_W.value)


def _signed(v, w):
    return v - (1 << w) if v >> (w - 1) else v


async def drive_and_capture(dut, samples, valid_prob=1.0):
    """Drive ``samples`` (with random idle gaps) and return captured outputs."""
    out = []
    dut.in_valid.value = 0
    dut.in_data.value = 0
    await start_clock_and_reset(dut)
    await FallingEdge(dut.clk)

    pending = list(samples)
    while pending or dut.out_valid.value:
        if dut.out_valid.value:
            out.append(dut.out_data.value.to_signed())
        if pending and random.random() < valid_prob:
            dut.in_valid.value = 1
            dut.in_data.value = pending.pop(0)
        else:
            dut.in_valid.value = 0
        await FallingEdge(dut.clk)
    return np.array(out, dtype=np.int64)


@cocotb.test()
async def test_impulse_response(dut):
    """A unit impulse returns the coefficients."""
    coeffs, _, out_w = config(dut)
    got = await drive_and_capture(dut, [1, 0, 0, 0, 0, 0])
    np.testing.assert_array_equal(got, fir_reference([1, 0, 0, 0, 0, 0], coeffs, out_w))
    assert list(got[:4]) == coeffs


@cocotb.test()
async def test_step_response(dut):
    """A step settles at sum(coeffs)."""
    coeffs, _, out_w = config(dut)
    got = await drive_and_capture(dut, [1] * 10)
    assert got[-1] == sum(coeffs)
    np.testing.assert_array_equal(got, fir_reference([1] * 10, coeffs, out_w))


@cocotb.test()
async def test_random_samples_with_gaps(dut):
    """Full-scale random input with random in_valid gaps matches numpy."""
    coeffs, in_w, out_w = config(dut)
    lo, hi = -(1 << (in_w - 1)), (1 << (in_w - 1)) - 1
    x = [random.randint(lo, hi) for _ in range(500)] + [lo] * 8 + [hi] * 8
    got = await drive_and_capture(dut, x, valid_prob=0.7)
    exp = fir_reference(x, coeffs, out_w)
    assert len(got) == len(exp), f"{len(got)} outputs, expected {len(exp)}"
    bad = np.nonzero(got != exp)[0]
    assert bad.size == 0, f"{bad.size} mismatches, first at {bad[0]}: got {got[bad[0]]} exp {exp[bad[0]]}"


@cocotb.test()
async def test_sine_wave(dut):
    """A sampled sine wave filters exactly as numpy predicts."""
    coeffs, in_w, out_w = config(dut)
    amp = (1 << (in_w - 1)) - 1
    x = np.round(amp * np.sin(2 * np.pi * np.arange(256) / 32)).astype(int).tolist()
    got = await drive_and_capture(dut, x)
    np.testing.assert_array_equal(got, fir_reference(x, coeffs, out_w))
