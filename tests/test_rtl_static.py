"""Static RTL checks: pyslang elaboration, Verilator lint, and interface
consistency between the RTL, the testbenches and the register spec."""

import shutil
import subprocess

import pytest

from python_for_soc_verification.paths import REGS_DIR, RTL_DIR
from python_for_soc_verification.regmodel import RegisterMap
from python_for_soc_verification.rtl_inspect import inspect_rtl

RTL_FILES = sorted(RTL_DIR.glob("*.v"))


@pytest.fixture(scope="module")
def rtl():
    return inspect_rtl(RTL_FILES)


def test_pyslang_no_diagnostics(rtl):
    assert rtl.errors == 0 and rtl.warnings == 0, rtl.report
    assert set(rtl.modules) == {"sync_fifo", "fir_filter", "axil_timer"}


@pytest.mark.parametrize("path", RTL_FILES, ids=lambda p: p.name)
def test_verilator_lint(path):
    if shutil.which("verilator") is None:
        pytest.skip("verilator not installed")
    res = subprocess.run(["verilator", "--lint-only", "-Wall", str(path)],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_axil_timer_has_full_axi_lite_interface(rtl):
    """cocotbext-axi's AxiLiteBus.from_prefix(dut, 's_axil') needs these."""
    ports = {p.name: p for p in rtl.modules["axil_timer"].ports}
    channels = {
        "aw": ["addr", "prot", "valid", "ready"],
        "w": ["data", "strb", "valid", "ready"],
        "b": ["resp", "valid", "ready"],
        "ar": ["addr", "prot", "valid", "ready"],
        "r": ["data", "resp", "valid", "ready"],
    }
    for ch, sigs in channels.items():
        for s in sigs:
            assert f"s_axil_{ch}{s}" in ports, f"missing s_axil_{ch}{s}"
    assert ports["s_axil_wdata"].width == 32 and ports["s_axil_wstrb"].width == 4


def test_axil_timer_address_space_fits_register_map(rtl):
    rm = RegisterMap.from_rdl(REGS_DIR / "soc_timer.rdl")
    addr_w = rtl.modules["axil_timer"].port("s_axil_awaddr").width
    assert max(r.offset for r in rm) + 4 <= 1 << addr_w
