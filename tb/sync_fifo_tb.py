"""cocotb testbench for rtl/sync_fifo.v.

* directed tests: fill to full, drain to empty, overflow/underflow protection
* constrained-random stimulus (cocotb-coverage CRV) with phase-dependent weights
* functional coverage (cocotb-coverage) with a coverage goal

Timing: inputs are driven on the falling edge; at the same point the DUT
outputs are stable (they last changed on the previous rising edge), so the
reference model is checked and advanced there.
"""

import logging
import os

import cocotb
from cocotb.triggers import FallingEdge
from cocotb_coverage.coverage import CoverCross, CoverPoint, coverage_db
from cocotb_coverage.crv import Randomized

from common import start_clock_and_reset
from python_for_soc_verification.models import FifoModel

log = logging.getLogger("cocotb.tb.sync_fifo")


def params(dut):
    return int(dut.DATA_W.value), int(dut.DEPTH.value)


class FifoChecker:
    def __init__(self, dut):
        self.dut = dut
        self.data_w, self.depth = params(dut)
        self.model = FifoModel(self.depth)
        self.reads = 0
        self.writes = 0
        self._sample = self._make_sampler()

    def _make_sampler(self):
        depth = self.depth

        def op_name(wr, rd):
            return {(0, 0): "idle", (1, 0): "write", (0, 1): "read", (1, 1): "write_read"}[(wr, rd)]

        @CoverPoint("fifo.level", xf=lambda m, wr, rd: m.count, bins=list(range(depth + 1)))
        @CoverPoint("fifo.op", xf=lambda m, wr, rd: op_name(wr, rd),
                    bins=["idle", "write", "read", "write_read"])
        @CoverPoint("fifo.write_when_full", xf=lambda m, wr, rd: bool(wr and m.full), bins=[True])
        @CoverPoint("fifo.read_when_empty", xf=lambda m, wr, rd: bool(rd and m.empty), bins=[True])
        @CoverCross("fifo.level_x_op", items=["fifo.level", "fifo.op"])
        def sample(m, wr, rd):
            pass

        return sample

    def check_outputs(self):
        dut, m = self.dut, self.model
        assert int(dut.count.value) == m.count, f"count {int(dut.count.value)} != model {m.count}"
        assert bool(dut.full.value) == m.full, "full flag mismatch"
        assert bool(dut.empty.value) == m.empty, "empty flag mismatch"
        if not m.empty:
            got = int(dut.rd_data.value)
            assert got == m.head, f"rd_data {got:#x} != expected {m.head:#x}"

    async def cycle(self, wr_en: int, wr_data: int, rd_en: int):
        """Drive one cycle of stimulus (call on a falling edge)."""
        self.check_outputs()
        self._sample(self.model, wr_en, rd_en)
        self.dut.wr_en.value = wr_en
        self.dut.wr_data.value = wr_data
        self.dut.rd_en.value = rd_en
        did_wr, did_rd, _ = self.model.clock(bool(wr_en), wr_data, bool(rd_en))
        self.writes += did_wr
        self.reads += did_rd
        await FallingEdge(self.dut.clk)


async def setup(dut) -> FifoChecker:
    dut.wr_en.value = 0
    dut.rd_en.value = 0
    dut.wr_data.value = 0
    await start_clock_and_reset(dut)
    await FallingEdge(dut.clk)
    return FifoChecker(dut)


@cocotb.test()
async def test_fill_and_drain(dut):
    """Write until full (plus extra writes that must be dropped), then read
    until empty (plus extra reads that must be ignored)."""
    chk = await setup(dut)
    for i in range(chk.depth + 3):
        await chk.cycle(1, i & ((1 << chk.data_w) - 1), 0)
    assert chk.model.full and chk.writes == chk.depth
    for _ in range(chk.depth + 3):
        await chk.cycle(0, 0, 1)
    assert chk.model.empty and chk.reads == chk.depth
    await chk.cycle(0, 0, 0)


@cocotb.test()
async def test_simultaneous_read_write(dut):
    """Read and write in the same cycle keeps the level constant."""
    chk = await setup(dut)
    for i in range(chk.depth // 2):
        await chk.cycle(1, i, 0)
    level = chk.model.count
    for i in range(50):
        await chk.cycle(1, 0x40 + i, 1)
        assert chk.model.count == level
    await chk.cycle(0, 0, 0)


class FifoStim(Randomized):
    """One cycle of FIFO stimulus. ``phase`` biases traffic so random runs
    reach both full and empty."""

    def __init__(self, data_w: int):
        super().__init__()
        self.phase = "mixed"
        self.wr_en = 0
        self.rd_en = 0
        self.data = 0
        self.add_rand("wr_en", [0, 1])
        self.add_rand("rd_en", [0, 1])
        self.data_w = data_w
        self.add_constraint(self._weights)

    def _weights(self, rd_en, wr_en):
        # A constraint returning a number is a distribution weight.
        w = {"fill": (0.85, 0.2), "drain": (0.2, 0.85), "mixed": (0.5, 0.5)}[self.phase]
        return (w[0] if wr_en else 1 - w[0]) * (w[1] if rd_en else 1 - w[1])

    def post_randomize(self):
        import random
        self.data = random.getrandbits(self.data_w)


@cocotb.test()
async def test_random_with_coverage(dut):
    """Constrained-random traffic until the coverage goal is met."""
    chk = await setup(dut)
    stim = FifoStim(chk.data_w)
    goal = float(os.getenv("FIFO_COV_GOAL", "100"))
    phases = ["fill", "mixed", "drain", "mixed"]
    cycles = 0
    while cycles < 20000:
        stim.phase = phases[(cycles // (4 * chk.depth)) % len(phases)]
        stim.randomize()
        await chk.cycle(stim.wr_en, stim.data, stim.rd_en)
        cycles += 1
        if cycles % 256 == 0 and coverage_db["fifo"].cover_percentage >= goal:
            break
    await chk.cycle(0, 0, 0)

    coverage_db.report_coverage(log.info, bins=False)
    coverage_db.export_to_xml(filename="fifo_coverage.xml")
    pct = coverage_db["fifo"].cover_percentage
    log.info("%d cycles, %d writes, %d reads, coverage %.1f%%", cycles, chk.writes, chk.reads, pct)
    assert pct >= goal, f"functional coverage {pct:.1f}% below goal {goal}%"
