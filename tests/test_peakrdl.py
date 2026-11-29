"""PeakRDL generators run cleanly on the register spec and agree with the
Python register model."""

import re
import shutil
import subprocess

import pytest

from python_for_soc_verification.paths import REGS_DIR
from python_for_soc_verification.regmodel import RegisterMap

RDL = REGS_DIR / "soc_timer.rdl"


def peakrdl(*args):
    exe = shutil.which("peakrdl")
    if exe is None:
        pytest.skip("peakrdl not installed")
    res = subprocess.run([exe, *args], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return res


def test_c_header_matches_model(tmp_path):
    header = tmp_path / "soc_timer.h"
    peakrdl("c-header", str(RDL), "-o", str(header))
    text = header.read_text()
    rm = RegisterMap.from_rdl(RDL)
    for reg in rm:
        for f in reg.fields:
            m = re.search(rf"#define SOC_TIMER__{reg.name}__{f.name}_bm (0x[0-9a-f]+)", text)
            assert m, f"{reg.name}.{f.name} missing from header"
            assert int(m.group(1), 16) == f.mask


@pytest.mark.parametrize("generator,out", [
    ("uvm", "soc_timer_uvm_pkg.sv"),
    ("html", "html"),
    ("ip-xact", "soc_timer.xml"),
    ("regblock", "regblock"),
])
def test_generators(tmp_path, generator, out):
    args = [generator, str(RDL), "-o", str(tmp_path / out)]
    if generator == "regblock":
        args += ["--cpuif", "axi4-lite-flat"]
    peakrdl(*args)
    assert (tmp_path / out).exists()
