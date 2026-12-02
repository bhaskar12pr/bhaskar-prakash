"""Build and run cocotb testbenches with cocotb's Python runner.

    run_sim("sync_fifo", ["sync_fifo.v"], "sync_fifo_tb", parameters={"DEPTH": 8})

Environment overrides: SIM (default icarus), WAVES=1 (dump FST), SEED.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping, Sequence

from cocotb_tools.check_results import get_results
from cocotb_tools.runner import Icarus, get_runner

from .paths import RTL_DIR, SIM_BUILD_DIR, TB_DIR


class SimulationFailure(AssertionError):
    pass


class _IcarusVcd(Icarus):
    """Icarus runner that lets $dumpfile write VCD.

    Without waves, cocotb passes ``-none`` to vvp, which suppresses every
    dump; the last format flag wins, so swap it for ``-vcd``.
    """

    def _test_command(self):
        return [["-vcd" if a == "-none" else a for a in cmd] for cmd in super()._test_command()]


def run_sim(
    toplevel: str,
    sources: Sequence[str | Path],
    test_module: str,
    *,
    parameters: Mapping[str, object] | None = None,
    extra_env: Mapping[str, str] | None = None,
    testcase: str | None = None,
    sim: str | None = None,
    waves: bool | None = None,
    vcd: bool = False,
    tag: str | None = None,
    includes: Sequence[str | Path] = (),
    build_args: Sequence[str] = (),
) -> Path:
    """Compile ``sources`` (relative to rtl/), run ``test_module`` from tb/,
    and return the build directory. Raises if any cocotb test fails.

    ``includes`` are include directories (relative to rtl/), ``build_args``
    are passed to the simulator compiler (e.g. ``["--assert"]`` for
    Verilator). ``vcd=True`` (Icarus only) also writes
    ``<build_dir>/waves.vcd``, which :mod:`python_for_soc_verification.waves`
    can read.
    """
    sim = sim or os.getenv("SIM", "icarus")
    if waves is None:
        waves = os.getenv("WAVES", "0") == "1"
    parameters = dict(parameters or {})

    name = tag or "_".join([test_module, *(f"{k}{v}" for k, v in sorted(parameters.items()))])
    build_dir = SIM_BUILD_DIR / sim / name
    build_dir.mkdir(parents=True, exist_ok=True)

    srcs = [Path(s) if Path(s).is_absolute() else RTL_DIR / s for s in sources]
    incdirs = [Path(d) if Path(d).is_absolute() else RTL_DIR / d for d in includes]
    build_args = list(build_args)
    if vcd:
        if sim != "icarus":
            raise ValueError("vcd=True is only supported with icarus")
        dump = build_dir / "vcd_dump.v"
        dump.write_text(
            "module vcd_dump;\n"
            f'  initial begin $dumpfile("{build_dir / "waves.vcd"}"); '
            f"$dumpvars(0, {toplevel}); end\n"
            "endmodule\n"
        )
        srcs.append(dump)
        build_args += ["-s", "vcd_dump"]

    if str(TB_DIR) not in sys.path:  # the runner forwards sys.path as PYTHONPATH
        sys.path.insert(0, str(TB_DIR))

    runner = _IcarusVcd() if vcd and not waves else get_runner(sim)
    runner.build(
        sources=srcs,
        includes=incdirs,
        hdl_toplevel=toplevel,
        parameters=parameters,
        build_args=build_args,
        build_dir=build_dir,
        always=True,
        waves=waves,
        timescale=("1ns", "1ps"),
    )
    try:
        results_xml = runner.test(
            hdl_toplevel=toplevel,
            test_module=test_module,
            testcase=testcase,
            test_dir=build_dir,
            extra_env=dict(extra_env or {}),
            waves=waves,
            seed=os.getenv("SEED"),
        )
    except RuntimeError as exc:
        # The simulator exited non-zero: $fatal, an SVA failure that calls
        # $stop (Verilator --assert), or a crash.
        raise SimulationFailure(f"{test_module}: simulator stopped early ({exc})") from exc
    num_tests, num_failed = get_results(results_xml)
    if num_tests == 0 or num_failed:
        raise SimulationFailure(
            f"{test_module}: {num_failed} of {num_tests} cocotb test(s) failed (see {results_xml})"
        )
    return build_dir
