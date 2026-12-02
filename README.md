# python_for_soc_verification

A working reference for verifying SoC IP with Python. Three small RTL blocks,
each verified with a different set of widely used Python verification
libraries, plus a pytest regression that runs everything.

| Library | Where it is used |
|---|---|
| **cocotb** (2.x) | All testbenches in `tb/`, Python runner in `sim.py` |
| **pyuvm** | UVM environment for the FIFO (`tb/sync_fifo_uvm_tb.py`) |
| **cocotbext-axi** | AXI4-Lite master for the timer (`tb/axil_timer_tb.py`) |
| **cocotb-coverage** | Functional coverage + constrained random (`tb/sync_fifo_tb.py`) |
| **numpy** | Bit-accurate FIR reference model (`models.py`) |
| **systemrdl-compiler** | Register spec → Python register model (`regmodel.py`) |
| **PeakRDL** | Register spec → C header, HTML, UVM RAL, IP-XACT, RTL (`make regs`) |
| **pyslang** | Full SystemVerilog elaboration and design database (`design_db.py`, `rtl_inspect.py`) |
| **vcdvcd** | Waveform summaries (`waves.py`) |
| **pytest / pytest-xdist** | Parallel, parameterized regression (`tests/`) |
| **Icarus Verilog / Verilator** | Simulation / lint |

## Layout

```
rtl/                       Designs under test (Verilog-2005)
  sync_fifo.v              parameterized FWFT synchronous FIFO
  fir_filter.v             4-tap signed FIR, parameterized coefficients
  axil_timer.v             AXI4-Lite timer peripheral with IRQ
  mini_soc/                complex SystemVerilog SoC (see "Parsing complex RTL")
regs/soc_timer.rdl         SystemRDL register map (source of truth for axil_timer)
tb/                        cocotb testbenches (one module per DUT/methodology)
  sync_fifo_tb.py          directed + constrained-random + functional coverage
  sync_fifo_uvm_tb.py      pyuvm: agent/driver/monitor/scoreboard/coverage/sequences
  axil_timer_tb.py         register tests generated from the RDL model
  fir_filter_tb.py         numpy-checked impulse, step, sine, random-with-gaps
  mini_soc_tb.py           SoC: 2 bus masters + DMA, reference memory, fairness, backpressure
  hdl/mini_soc_tb_top.sv   wrapper that flattens the SoC's struct/array ports
src/python_for_soc_verification/
  sim.py                   run_sim(): build + run + fail on any cocotb failure
  regmodel.py              RegisterMap / Register / Field from SystemRDL
  regaccess.py             RegisterBlock: read/write registers by name over AXI-Lite
  models.py                FifoModel, fir_reference
  design_db.py             elaborated-design database: hierarchy, params, types, FSMs, SVA, diagnostics (CLI)
  rtl_inspect.py           pyslang-based RTL inspector (CLI)
  waves.py                 VCD summary (CLI)
tests/                     pytest regression
```

## Quick start

Install the simulators (Ubuntu/Debian):

```bash
sudo apt-get install -y iverilog verilator
```

Set up the package:

```bash
make install && source .venv/bin/activate
```

Run the full regression:

```bash
make test
```

Other targets:

```bash
make sim                   # simulations only
make unit                  # no simulator needed
make lint                  # Verilator -Wall + pyslang
make inspect               # RTL ports/parameters
make regs                  # PeakRDL outputs into build/regs/
WAVES=1 make sim           # dump FST waveforms into sim_build/
SEED=1234 make sim         # reproduce a random run
```

Run one testbench directly:

```python
from python_for_soc_verification.sim import run_sim
run_sim("sync_fifo", ["sync_fifo.v"], "sync_fifo_uvm_tb", parameters={"DEPTH": 32})
```

## What each testbench demonstrates

**`sync_fifo_tb`** drives on the falling edge and checks a cycle-accurate
Python model there. Random stimulus comes from a `cocotb_coverage.crv.Randomized`
class whose weights shift between fill/drain/mixed phases. The test runs until
the coverage goal (level × operation cross, write-when-full, read-when-empty)
is met, and exports `fifo_coverage.xml`.

**`sync_fifo_uvm_tb`** is the same DUT with a standard UVM structure in pyuvm:
sequence items, fill/drain/random sequences composed by a virtual sequence,
a driver, a monitor publishing on an analysis port, and a scoreboard and
coverage collector subscribing to it.

**`axil_timer_tb`** never hard-codes an address. Reset-value, bit-bash,
read-only and byte-strobe tests iterate over the SystemRDL model, so new
registers are covered automatically. Directed tests check the compare-match
interrupt, write-1-to-clear, masking and SLVERR on unmapped addresses.

**`fir_filter_tb`** compares the RTL against `numpy.convolve` (with
two's-complement wrap) for random input with random `in_valid` gaps, and runs
under three coefficient sets via pytest parameters.

## Parsing complex RTL

`rtl/mini_soc/` is a deliberately feature-dense SystemVerilog design (about
520 lines): a package with packed structs, enums and an unpacked array of
structs as an address map; an interface with modports and embedded SVA;
interface arrays as module ports; generate loops; lowRISC-style `FF` and
`ASSERT` macros from an include file; elaboration-time `$error` checks; a
round-robin arbiter, crossbar, SRAM slaves and a DMA engine with an
enum-typed FSM.

```
mini_soc_top  (2 external masters + DMA  ->  crossbar  ->  4 SRAMs)
  m_bus[0..2], s_bus[0..3] : simple_bus_if
  u_dma                    : dma_engine
  u_xbar                   : bus_xbar #(NM=3)
    g_arb[0..3].u_arb      : rr_arbiter #(N=3)
  g_sram[0..3].u_sram      : sram_slave #(LATENCY = 1, 2, 3, 5 from soc_pkg)
```

How different tools handle it:

| Tool | Result |
|---|---|
| **pyslang** | Elaborates fully, 0 diagnostics; also caught a redundant `unique case` + `default` that Verilator missed |
| Verilator 5.020 `--lint-only -Wall` | Clean |
| pyverilog | Fails: Verilog-2005 only (`int unsigned`, packages, interfaces) |
| Icarus Verilog 12 | Fails: unpacked array of structs as a parameter |

`design_db.DesignDB` turns the elaborated design into Python data:

```python
from python_for_soc_verification.design_db import DesignDB
db = DesignDB.from_filelist("rtl/mini_soc/files.f", params={"NUM_EXT": 4})
db.instance("mini_soc_top.g_sram[3].u_sram").parameters["LATENCY"]   # '5'
db.types["soc_pkg::req_t"].fields      # [('addr', 32), ('wdata', 32), ('strb', 4), ('write', 1)]
db.fsms                                # u_dma.state_q: DMA_IDLE ... DMA_ERROR
db.assertions                          # 34 labeled SVA assertions with their instance paths
db.diagnostics                         # compile and analysis-pass findings, with codes
```

```bash
make analyze               # hierarchy, types, FSMs, assertions for the mini SoC
python -m python_for_soc_verification.design_db rtl/mini_soc/files.f --tree -G NUM_EXT=6
```

`tests/test_complex_rtl.py` checks the elaborated structure: instance counts
after generate, parameters resolved from package arrays, top-parameter
overrides propagating down the hierarchy, struct and enum layouts, FSM
extraction, assertions per instance, and `SYNTHESIS` define handling. It
also plants 14 common RTL bugs in a copy of the design and checks that each
is reported with the right diagnostic code:

| Injected bug | Diagnostic |
|---|---|
| typo in a signal or struct field | `UnknownMember` |
| wrong port name on an instance | `PortDoesNotExist` |
| missing `import soc_pkg::*` | `UndeclaredIdentifier` |
| width truncation | `WidthTruncate` |
| driving a modport input | `InputPortAssign` |
| `assign` and `always_ff` driving the same variable | `MixedVarAssigns` (analysis pass) |
| bad parameter that trips an elaboration `$error` | `ErrorTask` |
| integer assigned to an enum | `NoImplicitConversion` |
| misspelled module | `UnknownModule` |
| interface array size mismatch | `PortConnDimensionsMismatch` |
| missing `endmodule` | `ExpectedToken` |
| undefined macro | `UnknownDirective` |
| `unique case` with `default` | `CaseRedundantDefault` |

### Simulating the mini SoC (cocotb + Verilator with SVA)

`tests/test_mini_soc_sim.py` runs `tb/mini_soc_tb.py` on Verilator with
`--assert`, through a thin wrapper (`tb/hdl/mini_soc_tb_top.sv`) that
flattens the struct and array ports. All the SVA in the RTL (bus protocol,
arbiter one-hot and lock, crossbar response routing, DMA index range) act as
live checkers. cocotb 2.x needs **Verilator ≥ 5.036**; the test uses one on
`PATH` or under `/opt/verilator-*/bin`, and skips otherwise. (Ubuntu 24.04's
apt package is 5.020, so build it from source; see below.)

| Test | Checks |
|---|---|
| `test_read_write_and_latency_per_slave` | data, and per-slave latency equal to `LATENCY` read **from the RTL with pyslang** |
| `test_byte_strobes` | byte lanes on every slave |
| `test_decode_error` | `RESP_DECERR` for unmapped addresses, memory undisturbed |
| `test_concurrent_random_traffic` | 2 masters × 400 random ops against a reference memory model, with contention measured |
| `test_round_robin_fairness` | grants strictly alternate (`0101…`) on the slowest slave |
| `test_dma_copy` / `_zero_length` / `_error_and_recovery` | DMA engine function, DONE/ERROR states, recovery |
| `test_dma_with_concurrent_masters` | DMA under random traffic from both masters |
| `test_backpressure` | random SRAM `stall`; checks that every arbiter's grant lock is exercised (read from RTL internals) |
| `test_sva_catches_protocol_violation` | the testbench changes a stalled request on purpose; `simple_bus_if.a_req_stable` must stop the simulation |

Ten RTL bugs were planted one at a time; nine are caught, two of them also
by RTL assertions (`a_lock_holds`, `a_idx_in_range`). The tenth, removing the
crossbar's busy-slave mask, is behaviorally equivalent with these SRAM
slaves (they never accept while busy), so no test can see it.

Building Verilator 5.040:

```bash
git clone --depth 1 --branch v5.040 https://github.com/verilator/verilator.git
cd verilator && autoconf && ./configure --prefix=/opt/verilator-5.040 && make -j"$(nproc)" && sudo make install
```

### Industrial RTL: lowRISC Ibex

`make ibex` clones the [Ibex](https://github.com/lowRISC/ibex) RISC-V core
and elaborates `ibex_top` (about 55k lines, 230 files including the lowRISC
primitives) in about 0.3 s with 0 errors, in the default configuration and
in a maximum configuration (`SecureIbex` lockstep, I-cache, PMP, bitmanip,
branch predictor). In the maximum configuration it builds 247 instances,
including the shadow core. It finds the controller and load/store FSMs and
about 270 assertions in the active configuration.

## Regression

`pytest -n auto` runs 62 tests (with an Ibex checkout and Verilator ≥
5.036): 11 Icarus simulation configurations across the four Verilog
testbenches, the Verilator mini-SoC simulation and SVA test, Verilator lint and pyslang
elaboration of every RTL file, interface checks (RTL ports vs. the AXI-Lite
bus model, address width vs. register map), PeakRDL generator runs, unit
tests for the models, and the complex-RTL elaboration and bug-injection
tests.

Each testbench was checked against injected RTL bugs (overflow writes, pointer
errors, wrong tap, W1C clearing on any write, ignored byte strobes, missing
IRQ mask), and each bug made the regression fail.
