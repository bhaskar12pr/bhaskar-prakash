"""cocotb testbench for the mini SoC (rtl/mini_soc), via tb/hdl/mini_soc_tb_top.sv.

Runs on Verilator with --assert, so the SVA in the RTL (bus protocol,
arbiter one-hot/lock, crossbar response routing, DMA index range) are live
checkers in every test.

Expected per-slave latencies are read from the RTL itself with pyslang
(DesignDB), so the timing checks follow the package if it changes.

Timing convention: inputs are driven on the falling edge; outputs are
sampled in ReadOnly of that same falling edge (registered outputs are stable,
and combinational ready/rsp reflect the newly driven inputs).
"""

import os
import random
from dataclasses import dataclass

import cocotb
from cocotb.triggers import FallingEdge, ReadOnly

from common import start_clock_and_reset
from python_for_soc_verification.design_db import DesignDB
from python_for_soc_verification.paths import ROOT, RTL_DIR

# ---------------------------------------------------------------- design facts
_DB = DesignDB.from_filelist(RTL_DIR / "mini_soc" / "files.f", root=ROOT)
NUM_SLAVES = 4
SLAVE_LATENCY = [int(_DB.instance(f"mini_soc_top.g_sram[{s}].u_sram").parameters["LATENCY"])
                 for s in range(NUM_SLAVES)]
SLAVE_BASE = [0x0000_0000, 0x1000_0000, 0x2000_0000, 0x3000_0000]
WORDS_PER_SLAVE = int(_DB.instance("mini_soc_top").parameters["SRAM_DEPTH"])
RESP = {v: k for k, v in _DB.types["soc_pkg::resp_e"].values.items()}   # 0 -> 'RESP_OKAY'
DMA_STATES = _DB.types["soc_pkg::dma_state_e"].values                    # 'DMA_DONE' -> 5

# Address-space partition so concurrent agents never touch the same words.
REGION = {"m0": range(0, 256), "m1": range(256, 512), "dma": range(512, WORDS_PER_SLAVE)}


def addr_of(slave: int, word: int) -> int:
    return SLAVE_BASE[slave] + 4 * word


# ------------------------------------------------------------------ models
class MemoryModel:
    """Word-addressed reference memory with byte strobes."""

    def __init__(self):
        self.words: dict[int, int] = {}

    def write(self, addr: int, data: int, strb: int):
        old = self.words.get(addr & ~3, 0)
        for b in range(4):
            if strb >> b & 1:
                old = (old & ~(0xFF << 8 * b)) | (data & (0xFF << 8 * b))
        self.words[addr & ~3] = old

    def read(self, addr: int) -> int:
        return self.words[addr & ~3]


@dataclass
class Rsp:
    rdata: int
    resp: str
    wait_cycles: int      # cycles req_valid was high before req_ready
    latency: int          # cycles from handshake to rsp_valid


class BusMaster:
    """Drives one external master port (m0_* / m1_*). One transaction at a time."""

    TIMEOUT = 2000

    def __init__(self, dut, prefix: str):
        self.dut = dut
        self.name = prefix
        self.sig = {n: getattr(dut, f"{prefix}_{n}") for n in (
            "req_valid", "req_ready", "addr", "wdata", "strb", "write",
            "rsp_valid", "rdata", "resp")}
        self.sig["req_valid"].value = 0
        self.ops = 0

    async def _xfer(self, addr, write, wdata=0, strb=0xF) -> Rsp:
        s, clk = self.sig, self.dut.clk
        await FallingEdge(clk)
        s["req_valid"].value = 1
        s["addr"].value = addr
        s["wdata"].value = wdata
        s["strb"].value = strb
        s["write"].value = int(write)

        wait = 0
        while True:
            await ReadOnly()
            ready = int(s["req_ready"].value)
            await FallingEdge(clk)
            if ready:
                break
            wait += 1
            assert wait < self.TIMEOUT, f"{self.name}: no req_ready for {addr:#x}"
        s["req_valid"].value = 0
        s["addr"].value = random.getrandbits(32)   # payload is don't-care after handshake

        latency = 0
        while True:
            latency += 1
            await ReadOnly()
            if int(s["rsp_valid"].value):
                rsp = Rsp(int(s["rdata"].value), RESP[int(s["resp"].value)], wait, latency)
                break
            await FallingEdge(clk)
            assert latency < self.TIMEOUT, f"{self.name}: no response for {addr:#x}"
        self.ops += 1
        return rsp

    async def write(self, addr, data, strb=0xF) -> Rsp:
        return await self._xfer(addr, True, data, strb)

    async def read(self, addr) -> Rsp:
        return await self._xfer(addr, False)


class Dma:
    def __init__(self, dut):
        self.dut = dut
        dut.dma_start.value = 0
        dut.dma_src.value = 0
        dut.dma_dst.value = 0
        dut.dma_num_words.value = 0

    async def copy(self, src, dst, num_words, timeout=50_000) -> tuple[bool, int]:
        """Start a copy and wait for DONE or ERROR. Returns (ok, cycles)."""
        dut = self.dut
        await FallingEdge(dut.clk)
        dut.dma_src.value = src
        dut.dma_dst.value = dst
        dut.dma_num_words.value = num_words
        dut.dma_start.value = 1
        await FallingEdge(dut.clk)
        dut.dma_start.value = 0
        cycles = 0
        while True:
            await ReadOnly()
            if int(dut.dma_done.value) or int(dut.dma_error.value):
                return bool(int(dut.dma_done.value)), cycles
            if num_words and cycles == 0:
                assert int(dut.dma_busy.value), "DMA not busy after start"
            await FallingEdge(dut.clk)
            cycles += 1
            assert cycles < timeout, "DMA timed out"


async def setup(dut):
    dut.sram_stall.value = 0
    m0, m1, dma = BusMaster(dut, "m0"), BusMaster(dut, "m1"), Dma(dut)
    await start_clock_and_reset(dut)
    return m0, m1, dma, MemoryModel()


# ------------------------------------------------------------------ tests
@cocotb.test()
async def test_read_write_and_latency_per_slave(dut):
    """Every slave stores data and answers with its configured latency."""
    m0, _, _, mem = await setup(dut)
    for s in range(NUM_SLAVES):
        for word in (0, 1, 100, 255):
            a, d = addr_of(s, word), random.getrandbits(32)
            w = await m0.write(a, d)
            assert w.resp == "RESP_OKAY"
            mem.write(a, d, 0xF)
            r = await m0.read(a)
            assert r.resp == "RESP_OKAY" and r.rdata == mem.read(a), f"slave {s} word {word}"
            assert r.latency == SLAVE_LATENCY[s], \
                f"slave {s}: latency {r.latency}, RTL says {SLAVE_LATENCY[s]}"
            assert r.wait_cycles == 0, "idle crossbar should accept immediately"


@cocotb.test()
async def test_byte_strobes(dut):
    m0, _, _, mem = await setup(dut)
    for s in range(NUM_SLAVES):
        a = addr_of(s, 7)
        await m0.write(a, 0x11223344)
        mem.write(a, 0x11223344, 0xF)
        for strb in (0b0001, 0b0110, 0b1000, 0b1010, 0b0000):
            d = random.getrandbits(32)
            await m0.write(a, d, strb)
            mem.write(a, d, strb)
            assert (await m0.read(a)).rdata == mem.read(a), f"slave {s} strb {strb:04b}"


@cocotb.test()
async def test_decode_error(dut):
    """Unmapped addresses get RESP_DECERR from the crossbar and do not
    disturb memory."""
    m0, _, _, _ = await setup(dut)
    await m0.write(addr_of(0, 0), 0xCAFEF00D)
    for a in (0x4000_0000, 0x0000_1000, 0x1000_2000, 0xFFFF_FFFC):
        w = await m0.write(a, 0xDEAD_BEEF)
        r = await m0.read(a)
        assert (w.resp, r.resp) == ("RESP_DECERR", "RESP_DECERR"), hex(a)
        assert r.latency == 1
    assert (await m0.read(addr_of(0, 0))).rdata == 0xCAFEF00D


async def random_traffic(master: BusMaster, mem: MemoryModel, n_ops: int, slaves=range(NUM_SLAVES)):
    words = REGION[master.name]
    written: list[int] = []
    for _ in range(n_ops):
        s = random.choice(list(slaves))
        if written and random.random() < 0.45:
            a = random.choice(written)
            r = await master.read(a)
            assert r.resp == "RESP_OKAY"
            assert r.rdata == mem.read(a), f"{master.name} read {a:#x}: {r.rdata:#x} != {mem.read(a):#x}"
        else:
            a = addr_of(s, random.choice(words))
            d, strb = random.getrandbits(32), random.choice([0xF, 0xF, 0xF, random.getrandbits(4)])
            if a not in mem.words:
                strb = 0xF   # first write to a word is full so the model is defined
            assert (await master.write(a, d, strb)).resp == "RESP_OKAY"
            mem.write(a, d, strb)
            written.append(a)


async def contention_monitor(dut, stats: dict):
    """Count cycles where both masters are stalled or request the same slave."""
    while True:
        await FallingEdge(dut.clk)
        await ReadOnly()
        v0, v1 = int(dut.m0_req_valid.value), int(dut.m1_req_valid.value)
        if v0 and v1 and int(dut.m0_addr.value) >> 28 == int(dut.m1_addr.value) >> 28:
            stats["same_slave"] += 1
        if (v0 and not int(dut.m0_req_ready.value)) or (v1 and not int(dut.m1_req_ready.value)):
            stats["stalled"] += 1


@cocotb.test()
async def test_concurrent_random_traffic(dut):
    """Two masters issue random reads/writes to all slaves at once."""
    m0, m1, _, mem = await setup(dut)
    stats = {"same_slave": 0, "stalled": 0}
    mon = cocotb.start_soon(contention_monitor(dut, stats))
    n = int(os.getenv("MINI_SOC_OPS", "400"))
    t0 = cocotb.start_soon(random_traffic(m0, mem, n))
    t1 = cocotb.start_soon(random_traffic(m1, mem, n))
    await t0
    await t1
    mon.cancel()
    dut._log.info("ops m0=%d m1=%d, same-slave cycles=%d, stalled cycles=%d",
                  m0.ops, m1.ops, stats["same_slave"], stats["stalled"])
    assert stats["same_slave"] > 20 and stats["stalled"] > 20, "arbitration was not exercised"


@cocotb.test()
async def test_round_robin_fairness(dut):
    """Both masters hammer the slowest slave; grants must alternate."""
    m0, m1, _, _ = await setup(dut)
    slow = SLAVE_LATENCY.index(max(SLAVE_LATENCY))
    order: list[str] = []

    async def hammer(m: BusMaster, word: int):
        for _ in range(40):
            await m.read(addr_of(slow, word))
            order.append(m.name)

    await m0.write(addr_of(slow, 0), 1)
    await m1.write(addr_of(slow, 256), 2)
    a = cocotb.start_soon(hammer(m0, 0))
    b = cocotb.start_soon(hammer(m1, 256))
    await a
    await b
    repeats = sum(x == y for x, y in zip(order, order[1:]))
    dut._log.info("completion order: %s", "".join("01"[o == "m1"] for o in order))
    assert repeats <= 1, f"not round-robin: {repeats} back-to-back grants to one master"


@cocotb.test()
async def test_dma_copy(dut):
    """DMA copies a block from slave 0 to slave 3."""
    m0, m1, dma, mem = await setup(dut)
    words = list(REGION["dma"])[:64]
    for w in words:
        d = random.getrandbits(32)
        await m0.write(addr_of(0, w), d)
        mem.write(addr_of(0, w), d, 0xF)
    ok, cycles = await dma.copy(addr_of(0, words[0]), addr_of(3, words[0]), len(words))
    assert ok, f"DMA error, state={int(dut.dma_state.value)}"
    # each word = read (latency 1) + write (latency 5) + handshakes
    assert cycles >= len(words) * (SLAVE_LATENCY[0] + SLAVE_LATENCY[3])
    for w in words:
        r = await m1.read(addr_of(3, w))
        assert r.rdata == mem.read(addr_of(0, w)), f"word {w}"
    dut._log.info("DMA copied %d words in %d cycles", len(words), cycles)


@cocotb.test()
async def test_dma_zero_length(dut):
    _, _, dma, _ = await setup(dut)
    ok, cycles = await dma.copy(addr_of(0, 512), addr_of(1, 512), 0)
    assert ok and cycles == 0


@cocotb.test()
async def test_dma_error_and_recovery(dut):
    """A DMA from an unmapped source stops in DMA_ERROR; the next copy works."""
    m0, _, dma, _ = await setup(dut)
    ok, _ = await dma.copy(0x5000_0000, addr_of(1, 512), 4)
    assert not ok and int(dut.dma_state.value) == DMA_STATES["DMA_ERROR"]
    await m0.write(addr_of(1, 600), 0x1234_5678)
    ok, _ = await dma.copy(addr_of(1, 600), addr_of(2, 600), 1)
    assert ok
    assert (await m0.read(addr_of(2, 600))).rdata == 0x1234_5678


@cocotb.test()
async def test_dma_with_concurrent_masters(dut):
    """DMA copies slave 1 -> slave 2 while both masters run random traffic."""
    m0, m1, dma, mem = await setup(dut)
    words = list(REGION["dma"])[:128]
    for w in words:
        d = random.getrandbits(32)
        await m0.write(addr_of(1, w), d)
        mem.write(addr_of(1, w), d, 0xF)
    t0 = cocotb.start_soon(random_traffic(m0, mem, 200))
    t1 = cocotb.start_soon(random_traffic(m1, mem, 200))
    ok, cycles = await dma.copy(addr_of(1, words[0]), addr_of(2, words[0]), len(words))
    await t0
    await t1
    assert ok
    for w in words:
        assert (await m0.read(addr_of(2, w))).rdata == mem.read(addr_of(1, w)), f"word {w}"
    dut._log.info("DMA under load: %d words in %d cycles", len(words), cycles)


async def random_stall(dut, prob: float):
    """Randomly assert per-SRAM backpressure every cycle."""
    while True:
        await FallingEdge(dut.clk)
        dut.sram_stall.value = sum(1 << s for s in range(NUM_SLAVES) if random.random() < prob)


async def arbiter_lock_coverage(dut, hits: list):
    """Count cycles in which each per-slave arbiter holds a locked grant
    (granted but not yet accepted). Reads RTL internals by hierarchy."""
    arbs = [dut.u_soc.u_xbar.g_arb[s].u_arb for s in range(NUM_SLAVES)]
    while True:
        await FallingEdge(dut.clk)
        await ReadOnly()
        for s, arb in enumerate(arbs):
            hits[s] += int(arb.locked_q.value)


@cocotb.test()
async def test_backpressure(dut):
    """Masters and DMA run while the SRAMs randomly refuse requests. This is
    the only case where requests wait at a slave, so it exercises the
    arbiter's grant lock (checked by a_req_stable on every bus)."""
    m0, m1, dma, mem = await setup(dut)
    words = list(REGION["dma"])[:48]
    for w in words:
        d = random.getrandbits(32)
        await m0.write(addr_of(0, w), d)
        mem.write(addr_of(0, w), d, 0xF)

    lock_hits = [0] * NUM_SLAVES
    stall = cocotb.start_soon(random_stall(dut, 0.4))
    cov = cocotb.start_soon(arbiter_lock_coverage(dut, lock_hits))
    t0 = cocotb.start_soon(random_traffic(m0, mem, 250))
    t1 = cocotb.start_soon(random_traffic(m1, mem, 250))
    ok, cycles = await dma.copy(addr_of(0, words[0]), addr_of(3, words[0]), len(words))
    await t0
    await t1
    stall.cancel()
    cov.cancel()
    await FallingEdge(dut.clk)
    dut.sram_stall.value = 0

    assert ok
    for w in words:
        assert (await m1.read(addr_of(3, w))).rdata == mem.read(addr_of(0, w))
    dut._log.info("arbiter locked-grant cycles per slave: %s", lock_hits)
    assert all(h > 0 for h in lock_hits), f"grant lock not exercised on every slave: {lock_hits}"


# ----------------------------------------------- deliberate protocol violation
@cocotb.test(skip=os.getenv("MINI_SOC_PROTOCOL_VIOLATION") != "1")
async def protocol_violation_is_caught_by_sva(dut):
    """Change the request while it is stalled. The RTL assertion
    simple_bus_if.a_req_stable must stop the simulation (run by pytest,
    which expects this test to fail)."""
    m0, _, _, _ = await setup(dut)
    slow = SLAVE_LATENCY.index(max(SLAVE_LATENCY))
    busy = cocotb.start_soon(m0.read(addr_of(slow, 0)))   # occupies the slow slave
    await FallingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.m1_req_valid.value = 1                            # stalls: slave is busy
    dut.m1_addr.value = addr_of(slow, 4)
    dut.m1_write.value = 0
    await FallingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.m1_req_ready.value) == 0, "m1 should be stalled"
    await FallingEdge(dut.clk)
    dut.m1_addr.value = addr_of(slow, 8)                  # illegal: payload changed
    for _ in range(5):
        await FallingEdge(dut.clk)
    await busy
