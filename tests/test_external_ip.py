"""Elaborate real open-source IP with pyslang (opt-in: needs a checkout).

    make ibex            # clones lowRISC Ibex into build/ext/ibex and runs this

or set IBEX_DIR to an existing checkout.
"""

import os
from pathlib import Path

import pytest

from python_for_soc_verification.design_db import DesignDB
from python_for_soc_verification.paths import ROOT

IBEX = Path(os.getenv("IBEX_DIR", ROOT / "build" / "ext" / "ibex"))

pytestmark = pytest.mark.skipif(not (IBEX / "rtl" / "ibex_top.sv").exists(),
                                reason="Ibex checkout not found (run `make ibex`)")


def ibex_sources():
    prim = IBEX / "vendor/lowrisc_ip/ip/prim/rtl"
    # OpenTitan-only primitives that Ibex does not use (they need lc_ctrl/racl packages).
    skip = ("prim_lc_", "prim_racl_", "prim_sdc_example")
    rtl = sorted(IBEX.glob("rtl/*.sv"))
    prim_files = [f for f in sorted(prim.glob("*.sv")) if not f.name.startswith(skip)]
    generic = sorted((IBEX / "vendor/lowrisc_ip/ip/prim_generic/rtl").glob("*.sv"))
    pkgs = [f for f in prim_files + rtl if f.name.endswith("pkg.sv")]
    files = pkgs + [f for f in rtl + prim_files + generic if f not in pkgs]
    incdirs = [prim, IBEX / "vendor/lowrisc_ip/dv/sv/dv_utils"]
    return files, incdirs


MAX_CONFIG = {
    "RV32B": "ibex_pkg::RV32BFull", "RV32M": "ibex_pkg::RV32MSingleCycle",
    "ICache": 1, "PMPEnable": 1, "SecureIbex": 1, "WritebackStage": 1, "BranchPredictor": 1,
}


@pytest.mark.parametrize("config", [{}, MAX_CONFIG], ids=["default", "max"])
def test_ibex_elaborates(config):
    files, incdirs = ibex_sources()
    db = DesignDB.from_files(files, incdirs, top="ibex_top", params=config)
    errors = [d for d in db.diagnostics if d.severity == "error"]
    assert not errors, "\n".join(map(str, errors[:20]))

    cores = db.find("ibex_core")
    fsm_names = {f.variable for f in db.fsms}
    assert {"ctrl_fsm_cs", "ls_fsm_cs"} <= fsm_names        # controller + LSU FSMs
    assert len(db.assertions) > 200
    if config.get("SecureIbex"):
        assert len(cores) == 2, "lockstep shadow core should be elaborated"
        assert db.find("ibex_lockstep")
    else:
        assert len(cores) == 1
