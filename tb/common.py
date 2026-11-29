"""Shared testbench helpers."""

from cocotb.clock import Clock
from cocotb.triggers import ClockCycles


async def start_clock_and_reset(dut, period_ns: int = 10, reset_cycles: int = 5):
    """Start ``dut.clk`` and pulse active-low ``dut.rst_n``."""
    Clock(dut.clk, period_ns, unit="ns").start()
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, reset_cycles)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)
