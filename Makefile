PY      ?= python
SIM     ?= icarus
REGS_OUT = build/regs
MINI_SOC_SRCS = $(shell grep -v '^+' rtl/mini_soc/files.f)

.PHONY: help install test sim unit lint inspect analyze ibex soc regs clean

help:
	@echo "make install   create .venv and install the package with dev extras"
	@echo "make test      full regression (static checks + all simulations), parallel"
	@echo "make sim       simulation tests only           (SIM=icarus WAVES=1 SEED=n)"
	@echo "make unit      model / register / static tests (no simulator)"
	@echo "make lint      Verilator lint + pyslang elaboration of rtl/"
	@echo "make inspect   print RTL ports and parameters (pyslang)"
	@echo "make analyze   elaborate rtl/mini_soc: hierarchy, types, FSMs, assertions"
	@echo "make ibex      clone lowRISC Ibex and elaborate it with pyslang"
	@echo "make soc       simulate the mini SoC (cocotb + Verilator >= 5.036, SVA on)"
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
	verilator --lint-only -Wall -Irtl/mini_soc --top-module mini_soc_top $(MINI_SOC_SRCS)
	$(PY) -m python_for_soc_verification.rtl_inspect rtl/*.v > /dev/null
	$(PY) -m python_for_soc_verification.design_db rtl/mini_soc/files.f > /dev/null

inspect:
	$(PY) -m python_for_soc_verification.rtl_inspect rtl/*.v

soc:
	$(PY) -m pytest -v tests/test_mini_soc_sim.py

analyze:
	$(PY) -m python_for_soc_verification.design_db rtl/mini_soc/files.f --all

ibex:
	test -d build/ext/ibex || git clone --depth 1 https://github.com/lowRISC/ibex.git build/ext/ibex
	$(PY) -m pytest -v tests/test_external_ip.py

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
