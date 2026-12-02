"""Simulate the SystemVerilog mini SoC with cocotb on Verilator (--assert).

cocotb 2.x needs Verilator >= 5.036. The test uses the first one it finds on
PATH or under /opt/verilator-*/bin, and skips if there is none.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from python_for_soc_verification.design_db import parse_filelist
from python_for_soc_verification.paths import ROOT, RTL_DIR, TB_DIR
from python_for_soc_verification.sim import SimulationFailure, run_sim

pytestmark = pytest.mark.sim

MIN_VERILATOR = (5, 36)


def _verilator_version(exe: str):
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout
    except OSError:
        return None
    m = re.search(r"Verilator (\d+)\.(\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def find_verilator() -> Path | None:
    candidates = [shutil.which("verilator")] + sorted(
        (str(p) for p in Path("/opt").glob("verilator-*/bin/verilator")), reverse=True)
    for exe in filter(None, candidates):
        v = _verilator_version(exe)
        if v and v >= MIN_VERILATOR:
            return Path(exe).parent
    return None


@pytest.fixture(scope="module")
def verilator_env():
    bindir = find_verilator()
    if bindir is None:
        pytest.skip(f"needs Verilator >= {MIN_VERILATOR[0]}.{MIN_VERILATOR[1]:03d} for cocotb")
    old = os.environ["PATH"]
    os.environ["PATH"] = f"{bindir}{os.pathsep}{old}"
    yield
    os.environ["PATH"] = old


def _run(**kwargs):
    files, incdirs, _ = parse_filelist(RTL_DIR / "mini_soc" / "files.f", ROOT)
    return run_sim(
        "mini_soc_tb_top",
        [*files, TB_DIR / "hdl" / "mini_soc_tb_top.sv"],
        "mini_soc_tb",
        sim="verilator",
        includes=incdirs,
        build_args=["--assert", "-Wno-fatal", "-j", "0"],
        **kwargs,
    )


def test_mini_soc(verilator_env):
    _run(tag="mini_soc")


def test_sva_catches_protocol_violation(verilator_env, capfd):
    """A testbench that changes a stalled request must be stopped by the
    RTL's a_req_stable assertion."""
    with pytest.raises(SimulationFailure):
        _run(tag="mini_soc_violation",
             testcase="protocol_violation_is_caught_by_sva",
             extra_env={"MINI_SOC_PROTOCOL_VIOLATION": "1"})
    out = capfd.readouterr()
    assert "a_req_stable" in out.out + out.err
