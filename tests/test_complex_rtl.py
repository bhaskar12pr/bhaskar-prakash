"""Parsing and elaborating complex SystemVerilog (rtl/mini_soc) with pyslang.

The mini SoC uses packages, packed structs, enums, interfaces with modports,
interface arrays as ports, generate loops, macros from an include file, SVA,
elaboration-time $error checks and an enum-typed FSM.

Positive tests check that the elaborated design matches the source. Negative
tests inject common RTL bugs into a copy of the design and check that each
one is reported with the expected diagnostic.
"""

import shutil
import subprocess

import pytest

from python_for_soc_verification.design_db import DesignDB, parse_filelist
from python_for_soc_verification.paths import ROOT, RTL_DIR

FILELIST = RTL_DIR / "mini_soc" / "files.f"


def load(**kwargs) -> DesignDB:
    return DesignDB.from_filelist(FILELIST, root=ROOT, **kwargs)


@pytest.fixture(scope="module")
def db():
    return load()


# ------------------------------------------------------------ clean design
def test_elaborates_without_diagnostics(db):
    assert db.diagnostics == [], "\n".join(map(str, db.diagnostics))
    assert db.tops == ["mini_soc_top"]


def test_instance_counts_after_generate(db):
    assert db.definitions() == {
        "mini_soc_top": 1,
        "simple_bus_if": 7,      # 3 master + 4 slave interface instances
        "dma_engine": 1,
        "bus_xbar": 1,
        "rr_arbiter": 4,         # one per slave, from a generate loop
        "sram_slave": 4,         # one per slave, from a generate loop
    }


def test_generate_paths(db):
    paths = {i.path for i in db.instances}
    for s in range(4):
        assert f"mini_soc_top.g_sram[{s}].u_sram" in paths
        assert f"mini_soc_top.u_xbar.g_arb[{s}].u_arb" in paths


def test_parameters_resolved_from_package_array(db):
    """LATENCY comes from soc_pkg::SLAVE_LATENCY[s] inside a generate loop."""
    lat = [db.instance(f"mini_soc_top.g_sram[{s}].u_sram").parameters["LATENCY"] for s in range(4)]
    assert lat == ["1", "2", "3", "5"]
    assert db.instance("mini_soc_top.u_xbar").parameters["NM"] == "3"
    assert {i.parameters["N"] for i in db.find("rr_arbiter")} == {"3"}


@pytest.mark.parametrize("num_ext", [1, 4, 7])
def test_top_parameter_override_propagates(num_ext):
    """Overriding NUM_EXT changes the master count all the way down."""
    d = load(params={"NUM_EXT": num_ext})
    assert d.errors == 0
    nm = num_ext + 1
    assert d.instance("mini_soc_top.u_xbar").parameters["NM"] == str(nm)
    assert {i.parameters["N"] for i in d.find("rr_arbiter")} == {str(nm)}
    assert sum(i.path.startswith("mini_soc_top.m_bus[") for i in d.instances) == nm


def test_package_types(db):
    t = db.types
    assert t["soc_pkg::req_t"].fields == [("addr", 32), ("wdata", 32), ("strb", 4), ("write", 1)]
    assert t["soc_pkg::req_t"].width == 69
    assert t["soc_pkg::rsp_t"].width == 34
    assert t["soc_pkg::resp_e"].values == {
        "RESP_OKAY": 0, "RESP_EXOKAY": 1, "RESP_SLVERR": 2, "RESP_DECERR": 3}
    assert t["soc_pkg::dma_status_t"].fields[-1] == ("state", 3)


def test_struct_and_interface_ports(db):
    top = db.instance("mini_soc_top")
    ports = {p.name: p for p in top.ports}
    assert ports["ext_req"].width == 69 * 2          # unpacked array of 2 x req_t
    assert "req_t" in ports["ext_req"].type
    assert ports["dma_cfg"].width == 80
    xbar_ports = {p.name: p.direction for p in db.instance("mini_soc_top.u_xbar").ports}
    assert xbar_ports["m_if"] == xbar_ports["s_if"] == "interface"


def test_fsm_extraction(db):
    assert len(db.fsms) == 1
    fsm = db.fsms[0]
    assert (fsm.instance, fsm.variable) == ("mini_soc_top.u_dma", "state_q")
    assert fsm.states == ["DMA_IDLE", "DMA_RD_REQ", "DMA_RD_WAIT", "DMA_WR_REQ",
                          "DMA_WR_WAIT", "DMA_DONE", "DMA_ERROR"]


def test_assertions_per_instance(db):
    labels = {}
    for a in db.assertions:
        labels.setdefault(a.instance, set()).add(a.label)
    assert len(db.assertions) == 34
    for i in range(3):
        assert labels[f"mini_soc_top.m_bus[{i}]"] == {"a_req_stable", "a_no_x_valid"}
    for s in range(4):
        assert labels[f"mini_soc_top.u_xbar.g_arb[{s}].u_arb"] == {
            "a_gnt_onehot", "a_gnt_has_req", "a_lock_holds"}
    assert labels["mini_soc_top.u_dma"] == {"a_idx_in_range"}


def test_every_design_unit_has_assertions(db):
    with_asserts = {db.instance(a.instance).definition for a in db.assertions}
    missing = set(db.definitions()) - with_asserts - {"mini_soc_top", "sram_slave"}
    assert not missing, f"no assertions in: {missing}"


def test_define_removes_assertions():
    """`ifndef SYNTHESIS guards are honored by the preprocessor."""
    d = load(defines={"SYNTHESIS": 1})
    assert d.errors == 0 and d.assertions == []


def test_procedural_block_styles(db):
    """Design rule: no plain always blocks, only always_ff / always_comb."""
    for defn, kinds in db.procedural_blocks.items():
        assert "AlwaysLatch" not in kinds, defn
        # 'Always' blocks here are concurrent assertions, which slang wraps
        # in an implicit always; there must be no other kind.
        assert set(kinds) <= {"AlwaysFF", "AlwaysComb", "Always"}, (defn, kinds)


def test_verilator_agrees():
    if shutil.which("verilator") is None:
        pytest.skip("verilator not installed")
    files, incdirs, _ = parse_filelist(FILELIST, ROOT)
    res = subprocess.run(
        ["verilator", "--lint-only", "-Wall", "--top-module", "mini_soc_top",
         *[f"-I{d}" for d in incdirs], *map(str, files)],
        capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


# ------------------------------------------------------- injected bugs
MUTATIONS = {
    # name: (file, original text, replacement, expected diagnostic code)
    "undeclared_signal": ("dma_engine.sv", "buf_d   = bus.rsp.rdata;",
                          "buf_d   = bus.rsp.rdatta;", "UnknownMember"),
    "struct_field_typo": ("bus_xbar.sv", "decode_addr(m_req[i].addr)",
                          "decode_addr(m_req[i].adr)", "UnknownMember"),
    "wrong_port_name": ("mini_soc_top.sv", ".cfg    (dma_cfg),",
                        ".cfgg   (dma_cfg),", "PortDoesNotExist"),
    "missing_import": ("dma_engine.sv", "  import soc_pkg::*;\n", "", "UndeclaredIdentifier"),
    "width_truncation": ("rr_arbiter.sv", "gnt_idx = i[$clog2(N)-1:0];",
                         "gnt_idx = i;", "WidthTruncate"),
    "write_modport_input": ("sram_slave.sv", "assign bus.rsp       = rsp_q;",
                            "assign bus.rsp       = rsp_q;\n  assign bus.req_valid = 1'b0;",
                            "InputPortAssign"),
    "mixed_drivers": ("dma_engine.sv", "  `FF(buf_q,   buf_d,   '0)",
                      "  `FF(buf_q,   buf_d,   '0)\n  assign buf_q = '0;", "MixedVarAssigns"),
    "elab_error_bad_latency": ("soc_pkg.sv", "'{1, 2, 3, 5}", "'{1, 0, 3, 5}", "ErrorTask"),
    "int_to_enum": ("dma_engine.sv", "default: state_d = DMA_IDLE;",
                    "default: state_d = 0;", "NoImplicitConversion"),
    "unknown_module": ("mini_soc_top.sv", "dma_engine u_dma (", "dma_engin u_dma (", "UnknownModule"),
    "interface_array_size": ("mini_soc_top.sv", "simple_bus_if s_bus [NUM_SLAVES]",
                             "simple_bus_if s_bus [NUM_SLAVES-1]", "PortConnDimensionsMismatch"),
    "missing_endmodule": ("rr_arbiter.sv", "endmodule", "", "ExpectedToken"),
    "undefined_macro": ("rr_arbiter.sv", "`FF(locked_q", "`FLOP(locked_q", "UnknownDirective"),
    "unique_case_with_default": ("dma_engine.sv", "    case (state_q)",
                                 "    unique case (state_q)", "CaseRedundantDefault"),
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_injected_bug_is_reported(name, tmp_path):
    fname, old, new, code = MUTATIONS[name]
    shutil.copytree(RTL_DIR / "mini_soc", tmp_path / "rtl" / "mini_soc")
    target = tmp_path / "rtl" / "mini_soc" / fname
    text = target.read_text()
    assert old in text, f"mutation anchor not found in {fname}"
    target.write_text(text.replace(old, new, 1))

    d = DesignDB.from_filelist(tmp_path / "rtl" / "mini_soc" / "files.f", root=tmp_path)
    codes = {x.code for x in d.diagnostics}
    assert code in codes, f"expected {code}, got {sorted(codes)}"
    hit = next(x for x in d.diagnostics if x.code == code)
    assert hit.file.endswith(fname) or code in ("UndeclaredIdentifier", "ErrorTask",
                                                "PortConnDimensionsMismatch")
