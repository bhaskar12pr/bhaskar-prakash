"""UVM-style testbench for rtl/sync_fifo.v, written with pyuvm.

    FifoTest
     └── FifoEnv
          ├── FifoAgent
          │    ├── uvm_sequencer
          │    ├── FifoDriver     drives wr/rd on the falling edge
          │    └── FifoMonitor    samples inputs+outputs, publishes FifoSample
          ├── FifoScoreboard      reference model check (uvm_subscriber)
          └── FifoCoverage        level x operation coverage (uvm_subscriber)

Sequences: FillSeq -> DrainSeq -> RandomSeq, run from FifoVirtualSeq.
"""

import random
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import FallingEdge, ReadOnly
from pyuvm import (
    ConfigDB,
    uvm_analysis_port,
    uvm_component,
    uvm_driver,
    uvm_env,
    uvm_sequence,
    uvm_sequence_item,
    uvm_sequencer,
    uvm_subscriber,
    uvm_test,
)

from common import start_clock_and_reset
from python_for_soc_verification.models import FifoModel


# --------------------------------------------------------------- items
class FifoItem(uvm_sequence_item):
    def __init__(self, name="fifo_item", wr_en=0, rd_en=0, data=0):
        super().__init__(name)
        self.wr_en = wr_en
        self.rd_en = rd_en
        self.data = data

    def randomize_with(self, p_wr=0.5, p_rd=0.5, data_w=8):
        self.wr_en = int(random.random() < p_wr)
        self.rd_en = int(random.random() < p_rd)
        self.data = random.getrandbits(data_w)

    def __str__(self):
        return f"wr={self.wr_en} rd={self.rd_en} data={self.data:#x}"


@dataclass
class FifoSample:
    """What the monitor sees in one cycle."""
    wr_en: int
    wr_data: int
    rd_en: int
    rd_data: int
    full: int
    empty: int
    count: int


# ----------------------------------------------------------- sequences
class BiasedSeq(uvm_sequence):
    p_wr = 0.5
    p_rd = 0.5

    def __init__(self, name, n_items=64, data_w=8):
        super().__init__(name)
        self.n_items = n_items
        self.data_w = data_w

    async def body(self):
        for _ in range(self.n_items):
            item = FifoItem("item")
            await self.start_item(item)
            item.randomize_with(self.p_wr, self.p_rd, self.data_w)
            await self.finish_item(item)


class FillSeq(BiasedSeq):
    p_wr, p_rd = 1.0, 0.0


class DrainSeq(BiasedSeq):
    p_wr, p_rd = 0.0, 1.0


class RandomSeq(BiasedSeq):
    pass


class FifoVirtualSeq(uvm_sequence):
    def __init__(self, name, seqr, depth, data_w):
        super().__init__(name)
        self.seqr, self.depth, self.data_w = seqr, depth, data_w

    async def body(self):
        d, w = self.depth, self.data_w
        await FillSeq("fill", d + 4, w).start(self.seqr)      # includes overflow attempts
        await DrainSeq("drain", d + 4, w).start(self.seqr)    # includes underflow attempts
        for _ in range(8):
            fill = RandomSeq("burst_fill", 4 * d, w)
            fill.p_wr, fill.p_rd = 0.8, 0.3
            drain = RandomSeq("burst_drain", 4 * d, w)
            drain.p_wr, drain.p_rd = 0.3, 0.8
            await fill.start(self.seqr)
            await RandomSeq("random", 4 * d, w).start(self.seqr)
            await drain.start(self.seqr)


# ---------------------------------------------------------- components
class FifoDriver(uvm_driver):
    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")

    async def run_phase(self):
        while True:
            item = await self.seq_item_port.get_next_item()
            await FallingEdge(self.dut.clk)
            self.dut.wr_en.value = item.wr_en
            self.dut.wr_data.value = item.data
            self.dut.rd_en.value = item.rd_en
            self.seq_item_port.item_done()


class FifoMonitor(uvm_component):
    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")
        self.ap = uvm_analysis_port("ap", self)

    async def run_phase(self):
        dut = self.dut
        while True:
            await FallingEdge(dut.clk)
            await ReadOnly()  # inputs driven this edge are now visible
            self.ap.write(FifoSample(
                wr_en=int(dut.wr_en.value),
                wr_data=int(dut.wr_data.value),
                rd_en=int(dut.rd_en.value),
                rd_data=int(dut.rd_data.value) if dut.rd_data.value.is_resolvable else -1,
                full=int(dut.full.value),
                empty=int(dut.empty.value),
                count=int(dut.count.value),
            ))


class FifoScoreboard(uvm_subscriber):
    def build_phase(self):
        self.model = FifoModel(ConfigDB().get(self, "", "DEPTH"))
        self.errors = 0
        self.checked_reads = 0

    def _check(self, what, got, exp):
        if got != exp:
            self.errors += 1
            self.logger.error(f"{what}: got {got} expected {exp}")

    def write(self, s: FifoSample):
        m = self.model
        self._check("count", s.count, m.count)
        self._check("full", bool(s.full), m.full)
        self._check("empty", bool(s.empty), m.empty)
        _, did_rd, popped = m.clock(bool(s.wr_en), s.wr_data, bool(s.rd_en))
        if did_rd:
            self._check("rd_data", s.rd_data, popped)
            self.checked_reads += 1

    def check_phase(self):
        self.logger.info(f"scoreboard: {self.checked_reads} reads checked, {self.errors} errors")
        assert self.errors == 0, f"{self.errors} scoreboard mismatches"
        assert self.checked_reads > 0, "no reads were checked"


class FifoCoverage(uvm_subscriber):
    def build_phase(self):
        self.depth = ConfigDB().get(self, "", "DEPTH")
        self.hits = set()

    def write(self, s: FifoSample):
        self.hits.add((s.count, s.wr_en, s.rd_en))

    def report_phase(self):
        total = (self.depth + 1) * 4
        pct = 100.0 * len(self.hits) / total
        self.logger.info(f"level x op coverage: {len(self.hits)}/{total} bins ({pct:.1f}%)")
        assert pct >= 90.0, f"coverage {pct:.1f}% below 90%"


class FifoAgent(uvm_component):
    def build_phase(self):
        self.seqr = uvm_sequencer("seqr", self)
        self.driver = FifoDriver("driver", self)
        self.monitor = FifoMonitor("monitor", self)

    def connect_phase(self):
        self.driver.seq_item_port.connect(self.seqr.seq_item_export)


class FifoEnv(uvm_env):
    def build_phase(self):
        self.agent = FifoAgent("agent", self)
        self.scoreboard = FifoScoreboard("scoreboard", self)
        self.coverage = FifoCoverage("coverage", self)

    def connect_phase(self):
        self.agent.monitor.ap.connect(self.scoreboard.analysis_export)
        self.agent.monitor.ap.connect(self.coverage.analysis_export)


# ---------------------------------------------------------------- test
@pyuvm.test()
class FifoTest(uvm_test):
    def build_phase(self):
        dut = cocotb.top
        ConfigDB().set(None, "*", "DUT", dut)
        ConfigDB().set(None, "*", "DEPTH", int(dut.DEPTH.value))
        ConfigDB().set(None, "*", "DATA_W", int(dut.DATA_W.value))
        self.env = FifoEnv("env", self)

    async def run_phase(self):
        self.raise_objection()
        dut = cocotb.top
        dut.wr_en.value = 0
        dut.rd_en.value = 0
        dut.wr_data.value = 0
        await start_clock_and_reset(dut)
        seq = FifoVirtualSeq("top_seq", self.env.agent.seqr,
                             int(dut.DEPTH.value), int(dut.DATA_W.value))
        await seq.start()
        await FallingEdge(dut.clk)
        await FallingEdge(dut.clk)
        self.drop_objection()
