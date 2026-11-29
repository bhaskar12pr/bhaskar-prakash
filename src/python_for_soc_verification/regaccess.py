"""Front-door register access: a RegisterMap bound to an AXI4-Lite master."""

from __future__ import annotations

from cocotbext.axi import AxiLiteMaster, AxiResp

from .regmodel import RegisterMap


class RegisterAccessError(Exception):
    pass


class RegisterBlock:
    """Read and write registers by name through ``cocotbext.axi.AxiLiteMaster``.

        regs = RegisterBlock(axil_master, RegisterMap.from_rdl(...))
        await regs.write("CTRL", EN=1, IRQ_EN=1)
        count = await regs.read("COUNT")
        match = await regs.read_field("STATUS", "MATCH")
    """

    def __init__(self, master: AxiLiteMaster, regmap: RegisterMap, base: int = 0):
        self.master = master
        self.map = regmap
        self.base = base

    def addr(self, reg: str) -> int:
        return self.base + self.map[reg].offset

    async def read(self, reg: str) -> int:
        resp = await self.master.read(self.addr(reg), 4)
        if resp.resp != AxiResp.OKAY:
            raise RegisterAccessError(f"read {reg}: {resp.resp.name}")
        return int.from_bytes(resp.data, "little")

    async def write(self, reg: str, value: int | None = None, **fields: int) -> None:
        """Write a full value, or field values (other fields take reset values)."""
        if value is None:
            value = self.map[reg].encode(**fields)
        elif fields:
            value = self.map[reg].encode(base=value, **fields)
        resp = await self.master.write(self.addr(reg), value.to_bytes(4, "little"))
        if resp.resp != AxiResp.OKAY:
            raise RegisterAccessError(f"write {reg}: {resp.resp.name}")

    async def modify(self, reg: str, **fields: int) -> int:
        """Read-modify-write the given fields, return the value written."""
        value = self.map[reg].encode(base=await self.read(reg), **fields)
        await self.write(reg, value)
        return value

    async def read_field(self, reg: str, field: str) -> int:
        return self.map[reg].field(field).extract(await self.read(reg))
