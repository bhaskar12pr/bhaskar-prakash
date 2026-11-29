"""Repository locations."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RTL_DIR = ROOT / "rtl"
TB_DIR = ROOT / "tb"
REGS_DIR = ROOT / "regs"
SIM_BUILD_DIR = ROOT / "sim_build"
