"""Register model built from a SystemRDL description.

The model is plain Python (no simulator needed), so the same object drives
cocotb tests, documentation checks and scripts.

    >>> rm = RegisterMap.from_rdl("regs/soc_timer.rdl")
    >>> hex(rm["COMPARE"].offset), hex(rm["COMPARE"].reset)
    ('0xc', '0x100')
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from systemrdl import RDLCompiler
from systemrdl.node import FieldNode, RegNode


@dataclass(frozen=True)
class Field:
    name: str
    lsb: int
    width: int
    reset: int
    sw_readable: bool
    sw_writable: bool
    volatile: bool          # hardware can change it (hw=w or hwset/hwclr)
    onwrite: str | None     # e.g. "woclr" for write-1-to-clear

    @property
    def msb(self) -> int:
        return self.lsb + self.width - 1

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb

    @property
    def is_plain_rw(self) -> bool:
        """Normal read/write storage: what software writes, it reads back."""
        return self.sw_readable and self.sw_writable and not self.volatile and self.onwrite is None

    def extract(self, reg_value: int) -> int:
        return (reg_value & self.mask) >> self.lsb

    def insert(self, reg_value: int, field_value: int) -> int:
        if field_value >> self.width:
            raise ValueError(f"{field_value:#x} does not fit in {self.width}-bit field {self.name}")
        return (reg_value & ~self.mask) | (field_value << self.lsb)


@dataclass(frozen=True)
class Register:
    name: str
    offset: int
    width: int
    fields: tuple[Field, ...]

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"{self.name} has no field {name!r}")

    @property
    def reset(self) -> int:
        value = 0
        for f in self.fields:
            value |= f.reset << f.lsb
        return value

    @property
    def rw_mask(self) -> int:
        """Bits that read back exactly what was written."""
        mask = 0
        for f in self.fields:
            if f.is_plain_rw:
                mask |= f.mask
        return mask

    @property
    def is_volatile(self) -> bool:
        return any(f.volatile for f in self.fields)

    @property
    def is_read_only(self) -> bool:
        return not any(f.sw_writable for f in self.fields)

    def encode(self, base: int | None = None, **fields: int) -> int:
        """Build a register value from field values, starting from ``base``
        (default: the reset value)."""
        value = self.reset if base is None else base
        for name, fv in fields.items():
            value = self.field(name).insert(value, fv)
        return value

    def decode(self, value: int) -> dict[str, int]:
        return {f.name: f.extract(value) for f in self.fields}


class RegisterMap:
    def __init__(self, name: str, registers: list[Register]):
        self.name = name
        self._regs = {r.name: r for r in registers}

    @classmethod
    def from_rdl(cls, path: str | Path, top: str | None = None) -> "RegisterMap":
        rdlc = RDLCompiler()
        rdlc.compile_file(str(path))
        root = rdlc.elaborate(top_def_name=top)
        top_node = root.top
        regs = []
        for node in top_node.descendants(unroll=True):
            if not isinstance(node, RegNode):
                continue
            fields = tuple(_field(f) for f in node.fields())
            regs.append(
                Register(
                    name=node.inst_name,
                    offset=node.absolute_address - top_node.absolute_address,
                    width=node.get_property("regwidth"),
                    fields=fields,
                )
            )
        return cls(top_node.inst_name, sorted(regs, key=lambda r: r.offset))

    def __getitem__(self, name: str) -> Register:
        return self._regs[name]

    def __iter__(self) -> Iterator[Register]:
        return iter(self._regs.values())

    def __len__(self) -> int:
        return len(self._regs)

    def by_offset(self, offset: int) -> Register:
        for r in self:
            if r.offset == offset:
                return r
        raise KeyError(f"no register at offset {offset:#x}")

    def table(self) -> str:
        lines = [f"{'Offset':<8}{'Register':<12}{'Reset':<12}Fields"]
        for r in self:
            fields = ", ".join(f"{f.name}[{f.msb}:{f.lsb}]" for f in r.fields)
            lines.append(f"{r.offset:#06x}  {r.name:<12}{r.reset:#010x}  {fields}")
        return "\n".join(lines)


def _field(f: FieldNode) -> Field:
    reset = f.get_property("reset")
    onwrite = f.get_property("onwrite")
    return Field(
        name=f.inst_name,
        lsb=f.lsb,
        width=f.width,
        reset=reset if isinstance(reset, int) else 0,
        sw_readable=f.is_sw_readable,
        sw_writable=f.is_sw_writable,
        volatile=f.is_volatile,
        onwrite=onwrite.name if onwrite is not None else None,
    )
