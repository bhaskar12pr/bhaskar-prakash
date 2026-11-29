"""cocotb testbench for rtl/axil_timer.v.

The bus model is cocotbext-axi's AxiLiteMaster. Register offsets, reset
values and access types all come from regs/soc_timer.rdl through the Python
register model, so the generic tests (reset values, bit-bash, read-only)
follow the spec automatically when registers are added.
"""

import random

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from cocotbext.axi import AxiLiteBus, AxiLiteMaster, AxiResp

from common import start_clock_and_reset
from python_for_soc_verification.paths import REGS_DIR
from python_for_soc_verification.regaccess import RegisterBlock
from python_for_soc_verification.regmodel import RegisterMap

REGMAP = RegisterMap.from_rdl(REGS_DIR / "soc_timer.rdl")


async def setup(dut) -> RegisterBlock:
    master = AxiLiteMaster(AxiLiteBus.from_prefix(dut, "s_axil"), dut.clk, dut.rst_n,
                           reset_active_level=False)
    await start_clock_and_reset(dut)
    return RegisterBlock(master, REGMAP)


@cocotb.test()
async def test_reset_values(dut):
    """Every register reads its SystemRDL reset value."""
    regs = await setup(dut)
    for reg in REGMAP:
        got = await regs.read(reg.name)
        assert got == reg.reset, f"{reg.name}: reset {got:#010x}, spec {reg.reset:#010x}"


@cocotb.test()
async def test_rw_bit_bash(dut):
    """Walking ones/zeros and random patterns on every read/write field."""
    regs = await setup(dut)
    for reg in REGMAP:
        if not reg.rw_mask:
            continue
        other_bits = (await regs.read(reg.name)) & ~reg.rw_mask
        patterns = [1 << b for b in range(reg.width) if reg.rw_mask >> b & 1]
        patterns += [~p & 0xFFFFFFFF for p in patterns]
        patterns += [random.getrandbits(32) for _ in range(8)] + [0, 0xFFFFFFFF]
        for value in patterns:
            await regs.write(reg.name, value)
            got = await regs.read(reg.name)
            exp = (value & reg.rw_mask) | other_bits
            assert got == exp, f"{reg.name}: wrote {value:#010x}, read {got:#010x}, expected {exp:#010x}"
        await regs.write(reg.name, reg.reset)


@cocotb.test()
async def test_read_only_registers(dut):
    """Writes to read-only registers are accepted (OKAY) and ignored."""
    regs = await setup(dut)
    for reg in REGMAP:
        if not reg.is_read_only:
            continue
        before = await regs.read(reg.name)
        await regs.write(reg.name, ~before & 0xFFFFFFFF)
        assert await regs.read(reg.name) == before, f"{reg.name} changed after write"


@cocotb.test()
async def test_byte_strobes(dut):
    """Single-byte writes (unaligned AWADDR + WSTRB) only update that byte
    lane, on every read/write register."""
    regs = await setup(dut)
    for reg in REGMAP:
        if not reg.rw_mask:
            continue
        other_bits = (await regs.read(reg.name)) & ~reg.rw_mask
        expected = 0xA5A5A5A5 & reg.rw_mask | other_bits
        await regs.write(reg.name, 0xA5A5A5A5)
        for lane in range(4):
            byte = random.getrandbits(8)
            await regs.master.write(regs.addr(reg.name) + lane, bytes([byte]))
            merged = expected & ~(0xFF << 8 * lane) | byte << 8 * lane
            expected = merged & reg.rw_mask | other_bits
            got = await regs.read(reg.name)
            assert got == expected, f"{reg.name} lane {lane}: read {got:#010x}, expected {expected:#010x}"
        await regs.write(reg.name, reg.reset)


@cocotb.test()
async def test_unmapped_address_slverr(dut):
    """Accesses outside the register map return SLVERR."""
    regs = await setup(dut)
    end = max(r.offset for r in REGMAP) + 4
    for addr in (end, end + 4, 0xFC):
        rd = await regs.master.read(addr, 4)
        assert rd.resp == AxiResp.SLVERR, f"read {addr:#x}: {rd.resp}"
        wr = await regs.master.write(addr, b"\0\0\0\0")
        assert wr.resp == AxiResp.SLVERR, f"write {addr:#x}: {wr.resp}"


@cocotb.test()
async def test_timer_match_and_irq(dut):
    """COUNT runs to COMPARE, sets STATUS.MATCH, raises irq; W1C clears it."""
    regs = await setup(dut)
    compare = 40
    await regs.write("COMPARE", compare)
    await regs.write("CTRL", EN=1, IRQ_EN=1)

    await with_timeout(RisingEdge(dut.irq), 20 * compare, "ns")
    assert await regs.read_field("STATUS", "MATCH") == 1
    count = await regs.read("COUNT")
    assert count < compare, f"COUNT should have wrapped, got {count}"

    await regs.write("CTRL", EN=0, IRQ_EN=1)              # stop the timer, keep irq enabled
    await regs.write("STATUS", MATCH=0)                  # writing 0 must not clear
    assert await regs.read_field("STATUS", "MATCH") == 1
    assert dut.irq.value == 1

    await regs.write("STATUS", MATCH=1)                  # write-1-to-clear
    await ClockCycles(dut.clk, 1)
    assert dut.irq.value == 0
    assert await regs.read_field("STATUS", "MATCH") == 0

    await regs.write("CTRL", EN=1, IRQ_EN=0)              # masked: MATCH sets, irq stays low
    await with_timeout(_wait_match(regs), 20 * compare, "ns")
    assert dut.irq.value == 0


async def _wait_match(regs):
    while not await regs.read_field("STATUS", "MATCH"):
        pass


@cocotb.test()
async def test_counter_disable_holds(dut):
    """Clearing CTRL.EN freezes COUNT."""
    regs = await setup(dut)
    await regs.write("CTRL", EN=1)
    await ClockCycles(dut.clk, 20)
    await regs.write("CTRL", EN=0)
    frozen = await regs.read("COUNT")
    assert frozen > 0
    await ClockCycles(dut.clk, 20)
    assert await regs.read("COUNT") == frozen
