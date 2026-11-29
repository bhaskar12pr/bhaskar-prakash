"""Simulation regression: each test builds an RTL configuration and runs a
cocotb testbench from tb/ on it (Icarus by default, SIM=... to change)."""

import pytest

from python_for_soc_verification.sim import run_sim
from python_for_soc_verification.waves import summarize

pytestmark = pytest.mark.sim


@pytest.mark.parametrize("depth", [4, 16])
@pytest.mark.parametrize("data_w", [8, 32])
def test_sync_fifo(depth, data_w):
    run_sim("sync_fifo", ["sync_fifo.v"], "sync_fifo_tb",
            parameters={"DEPTH": depth, "DATA_W": data_w})


@pytest.mark.parametrize("depth", [8, 32])
def test_sync_fifo_pyuvm(depth):
    run_sim("sync_fifo", ["sync_fifo.v"], "sync_fifo_uvm_tb", parameters={"DEPTH": depth})


def test_axil_timer():
    run_sim("axil_timer", ["axil_timer.v"], "axil_timer_tb")


FIR_CONFIGS = {
    "default": {},
    "highpass": {"C0": -1, "C1": 3, "C2": -3, "C3": 1},
    "extreme": {"C0": -128, "C1": 127, "C2": -128, "C3": 127},
}


@pytest.mark.parametrize("name", FIR_CONFIGS)
def test_fir_filter(name):
    run_sim("fir_filter", ["fir_filter.v"], "fir_filter_tb", parameters=FIR_CONFIGS[name])


def test_fir_filter_waveform():
    """Dump a VCD and check activity on the interface with vcdvcd."""
    build = run_sim("fir_filter", ["fir_filter.v"], "fir_filter_tb",
                    testcase="test_step_response", vcd=True, tag="fir_filter_vcd")
    sigs = summarize(build / "waves.vcd")
    assert sigs["fir_filter.out_valid"].toggles >= 2
    assert sigs["fir_filter.clk"].toggles > 20
    assert sigs["fir_filter.out_data[17:0]"].toggles > 0
