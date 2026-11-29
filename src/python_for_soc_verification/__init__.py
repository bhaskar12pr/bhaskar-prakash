"""Python building blocks for SoC verification.

Modules
-------
regmodel     SystemRDL register model (systemrdl-compiler)
regaccess    Front-door register access over AXI4-Lite (cocotbext-axi)
models       Golden reference models (FIFO, FIR via numpy)
sim          Build-and-run helper around cocotb's Python runner
rtl_inspect  RTL parsing and port/parameter extraction (pyslang)
waves        VCD waveform summaries (vcdvcd)
"""

__version__ = "0.1.0"
