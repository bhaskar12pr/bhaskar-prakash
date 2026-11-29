PY      ?= python
SIM     ?= icarus
REGS_OUT = build/regs

.PHONY: help install test sim unit lint inspect regs clean

help:
	@echo "make install   create .venv and install the package with dev extras"
	@echo "make test      full regression (static checks + all simulations), parallel"
	@echo "make sim       simulation tests only           (SIM=icarus WAVES=1 SEED=n)"
	@echo "make unit      model / register / static tests (no simulator)"
	@echo "make lint      Verilator lint + pyslang elaboration of rtl/"
	@echo "make inspect   print RTL ports and parameters (pyslang)"
	@echo "make regs      generate C header, HTML, UVM RAL, IP-XACT, regblock from regs/*.rdl"
	@echo "make clean     remove build outputs"

install:
	$(PY) -m venv .venv
	.venv/bin/pip install -e ".[dev]"

test:
	SIM=$(SIM) $(PY) -m pytest -n auto

sim:
	SIM=$(SIM) $(PY) -m pytest -n auto -m sim

unit:
	$(PY) -m pytest -m "not sim"

lint:
	@for f in rtl/*.v; do verilator --lint-only -Wall $$f || exit 1; done
	$(PY) -m python_for_soc_verification.rtl_inspect rtl/*.v > /dev/null

inspect:
	$(PY) -m python_for_soc_verification.rtl_inspect rtl/*.v

regs:
	mkdir -p $(REGS_OUT)
	peakrdl c-header regs/soc_timer.rdl -o $(REGS_OUT)/soc_timer.h
	peakrdl html     regs/soc_timer.rdl -o $(REGS_OUT)/html
	peakrdl uvm      regs/soc_timer.rdl -o $(REGS_OUT)/soc_timer_uvm_pkg.sv
	peakrdl ip-xact  regs/soc_timer.rdl -o $(REGS_OUT)/soc_timer.xml
	peakrdl regblock regs/soc_timer.rdl -o $(REGS_OUT)/regblock --cpuif axi4-lite-flat

clean:
	rm -rf sim_build build .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
