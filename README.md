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
| **pyslang** | RTL elaboration, port/parameter extraction (`rtl_inspect.py`) |
| **vcdvcd** | Waveform summaries (`waves.py`) |
| **pytest / pytest-xdist** | Parallel, parameterized regression (`tests/`) |
| **Icarus Verilog / Verilator** | Simulation / lint |

## Layout

```
rtl/                       Designs under test (Verilog-2005)
  sync_fifo.v              parameterized FWFT synchronous FIFO
  fir_filter.v             4-tap signed FIR, parameterized coefficients
  axil_timer.v             AXI4-Lite timer peripheral with IRQ
regs/soc_timer.rdl         SystemRDL register map (source of truth for axil_timer)
tb/                        cocotb testbenches (one module per DUT/methodology)
  sync_fifo_tb.py          directed + constrained-random + functional coverage
  sync_fifo_uvm_tb.py      pyuvm: agent/driver/monitor/scoreboard/coverage/sequences
  axil_timer_tb.py         register tests generated from the RDL model
  fir_filter_tb.py         numpy-checked impulse, step, sine, random-with-gaps
src/python_for_soc_verification/
  sim.py                   run_sim(): build + run + fail on any cocotb failure
  regmodel.py              RegisterMap / Register / Field from SystemRDL
  regaccess.py             RegisterBlock: read/write registers by name over AXI-Lite
  models.py                FifoModel, fir_reference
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

## Regression

`pytest -n auto` runs 29 tests: 11 simulation configurations across the four
testbenches, Verilator lint and pyslang elaboration of every RTL file,
interface checks (RTL ports vs. the AXI-Lite bus model, address width vs.
register map), PeakRDL generator runs, and unit tests for the models.

Each testbench was checked against injected RTL bugs (overflow writes, pointer
errors, wrong tap, W1C clearing on any write, ignored byte strobes, missing
IRQ mask), and each bug made the regression fail.
