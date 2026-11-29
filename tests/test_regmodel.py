"""The SystemRDL register model, without a simulator."""

import pytest

from python_for_soc_verification.paths import REGS_DIR
from python_for_soc_verification.regmodel import RegisterMap


@pytest.fixture(scope="module")
def rm():
    return RegisterMap.from_rdl(REGS_DIR / "soc_timer.rdl")


def test_offsets_and_resets(rm):
    expected = {
        "ID": (0x00, 0x50C0_0001),
        "CTRL": (0x04, 0),
        "SCRATCH": (0x08, 0),
        "COMPARE": (0x0C, 0x100),
        "COUNT": (0x10, 0),
        "STATUS": (0x14, 0),
    }
    assert {r.name: (r.offset, r.reset) for r in rm} == expected


def test_access_types(rm):
    assert rm["ID"].is_read_only and rm["COUNT"].is_read_only
    assert rm["COUNT"].is_volatile
    assert rm["CTRL"].rw_mask == 0b11
    assert rm["SCRATCH"].rw_mask == 0xFFFF_FFFF
    match = rm["STATUS"].field("MATCH")
    assert match.onwrite == "woclr" and match.volatile and not match.is_plain_rw


def test_encode_decode(rm):
    ctrl = rm["CTRL"]
    assert ctrl.encode(EN=1, IRQ_EN=1) == 0b11
    assert ctrl.encode(base=0b11, EN=0) == 0b10
    assert ctrl.decode(0b10) == {"EN": 0, "IRQ_EN": 1}
    with pytest.raises(ValueError):
        ctrl.encode(EN=2)
    assert rm.by_offset(0x0C).name == "COMPARE"


def test_table(rm):
    table = rm.table()
    assert "COMPARE" in table and "0x000c" in table
