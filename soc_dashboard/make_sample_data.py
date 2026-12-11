#!/usr/bin/env python3
"""Write deterministic example projects to projects/<name>/ for three fictional SoCs.

Each project gets its own folder with config.json and the four CSV files. Replace
them with your own data; the formats are described in README.md. Re-running this
script overwrites the sample folders.
"""
import csv
import datetime as dt
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "projects"
AS_OF = dt.date(2026, 11, 21)
METRIC_TARGETS = {"line": 98, "branch": 95, "toggle": 95, "fsm": 100, "assertion": 100, "functional": 100}
METRIC_SIZES = {"line": 9000, "branch": 4200, "toggle": 26000, "fsm": 160, "assertion": 300, "functional": 1400}
TIMEOUT_SIG = "[PH_TIMEOUT] Explicit timeout of <N> hit, indicating a probable testbench issue"
CRASH_SIG = "no UVM report summary (crash or killed)"


# --------------------------------------------------------------------------- project specs
# blocks: name -> dict(tests, start, floor, timeout_share, lag, features, sigs)
#   start/floor: fail probability in the first and the last run
#   lag: percentage points behind coverage target; also lowers testplan maturity

ORION = {
    "folder": "orion_soc", "seed": 20261121, "runs": 28, "seeds_per_test": 2, "maturity": 0.0,
    "blocks": {
        "cpu_cluster": dict(tests=["smoke_boot", "cache_coherency", "mmu_walk", "irq_latency", "wfi_wakeup",
                                   "atomic_ops", "debug_halt", "l2_ecc_inject", "branch_pred_stress", "multi_core_sync"],
                            start=0.22, floor=0.02, timeout_share=0.10, lag=1.5,
                            features=["Boot and reset", "Cache coherency", "Interrupts", "Debug"],
                            sigs=["[COH_SCB] snoop response mismatch line=<HEX> exp=<HEX> act=<HEX>",
                                  "[IRQ_LAT] interrupt latency <N> cycles exceeds limit <N>"]),
        "noc_fabric": dict(tests=["route_all_to_all", "qos_arbitration", "deadlock_stress", "backpressure",
                                  "addr_decode_err", "outstanding_max"],
                           start=0.25, floor=0.03, timeout_share=0.30, lag=2.5,
                           features=["Routing", "QoS", "Error handling"],
                           sigs=["[NOC_ORDER] response reordered on port <N> id=<N>", TIMEOUT_SIG]),
        "ddr_ctrl": dict(tests=["init_training", "refresh_timing", "bank_interleave", "ecc_single_bit",
                                "ecc_double_bit", "self_refresh_exit", "rw_turnaround", "power_down",
                                "phy_calib", "row_hammer_mitigation"],
                         start=0.45, floor=0.17, timeout_share=0.15, lag=9,
                         features=["Initialization and training", "Refresh and power", "ECC", "Performance"],
                         sigs=["[ECC_CHK] double-bit error not flagged addr=<HEX>",
                               "[DFI_TIMING] tRFC violated by <N> cycles on rank <N>",
                               "[DDR_SCB] read data mismatch addr=<HEX> exp=<HEX> act=<HEX>"]),
        "pcie_ctrl": dict(tests=["link_up_gen4", "ltssm_recovery", "msix_interrupts", "tlp_ordering",
                                 "completion_timeout", "aer_errors", "aspm_l1"],
                          start=0.35, floor=0.06, timeout_share=0.55, lag=6,
                          features=["Link training", "Transaction layer", "Error reporting", "Power management"],
                          sigs=[TIMEOUT_SIG, "[LTSSM] stuck in Recovery.RcvrLock for <N> us",
                                "[TLP_ORDER] posted write passed non-posted read tag=<N>"]),
        "usb3_ctrl": dict(tests=["enum_hs", "enum_ss", "bulk_xfer", "iso_xfer", "u1_u2_lpm", "hot_plug"],
                          start=0.20, floor=0.02, timeout_share=0.20, lag=3,
                          features=["Enumeration", "Transfers", "Link power"],
                          sigs=["[USB_PROTO] unexpected NYET in SS bulk transfer ep=<N>"]),
        "dma_engine": dict(tests=["mem2mem_basic", "scatter_gather", "chained_desc", "abort_midflight",
                                  "parallel_channels", "unaligned_xfer"],
                           start=0.18, floor=0.01, timeout_share=0.10, lag=1,
                           features=["Descriptors", "Channels", "Error handling"],
                           sigs=["[DMA_SCB] descriptor <N> byte count mismatch exp=<N> act=<N>"]),
        "io_mux": dict(tests=["pinmux_sel_all", "mux4to1_exhaustive", "pad_drive_strength", "alt_func_switch"],
                       start=0.10, floor=0.0, timeout_share=0.0, lag=0, small=True,
                       features=["Pin selection", "Electrical"],
                       sigs=["[MUX_CHK] ow mismatch s=<N> i=<HEX> exp=<N> act=<N>"]),
        "sec_crypto": dict(tests=["aes_kat", "sha256_kat", "key_ladder", "tamper_response",
                                  "secure_boot_verify", "side_channel_mask"],
                           start=0.20, floor=0.03, timeout_share=0.05, lag=2,
                           features=["Ciphers", "Key management", "Tamper"],
                           sigs=["[AES_KAT] ciphertext mismatch vector=<N>",
                                 "[TAMPER] alert not raised within <N> cycles"]),
    },
    # Hierarchy written into regression_runs.csv as subsystem and instance columns.
    "hierarchy_in_csv": True,
    "subsystems": {"compute_ss": ["cpu_cluster", "noc_fabric"], "memory_ss": ["ddr_ctrl", "dma_engine"],
                   "connectivity_ss": ["pcie_ctrl", "usb3_ctrl"], "platform_ss": ["io_mux", "sec_crypto"]},
    "instances": {"cpu_cluster": ["u_cpu_cl0", "u_cpu_cl1"], "noc_fabric": ["u_noc_main"],
                  "ddr_ctrl": ["u_ddr0", "u_ddr1"], "dma_engine": ["u_dma0"], "pcie_ctrl": ["u_pcie0"],
                  "usb3_ctrl": ["u_usb0", "u_usb1"], "io_mux": ["u_iomux_n", "u_iomux_s"],
                  "sec_crypto": ["u_sec0"]},
    # Instance-specific failure multipliers: u_ddr1 sits on the slower PHY corner.
    "instance_weight": {"u_ddr1": 1.5, "u_ddr0": 0.6, "u_usb1": 1.4, "u_cpu_cl1": 1.2},
    # Tests added to the regression partway through (run index they first run in).
    "late_tests": {("ddr_ctrl", "row_hammer_mitigation"): 10, ("sec_crypto", "side_channel_mask"): 16,
                   ("pcie_ctrl", "aspm_l1"): 6, ("cpu_cluster", "branch_pred_stress"): 12,
                   ("usb3_ctrl", "hot_plug"): 22, ("noc_fabric", "outstanding_max"): 25},
    # owners.csv rows: (owner, scope). The most specific scope wins, so u_ddr1 overrides memory_ss.
    "owners": [("Asha", "memory_ss"), ("Elif", "ddr_ctrl/u_ddr1"), ("Chen", "compute_ss"),
               ("Ben", "connectivity_ss"), ("Dana", "platform_ss"),
               ("Asha", "pcie_ctrl/u_pcie0/completion_timeout")],
    # bugs.csv owner column: bugs on u_ddr1 belong to its owner, not the memory_ss owner.
    "bug_owner": {"DV-101": "Elif", "DV-103": "Elif", "DV-105": "Asha", "DV-113": "Asha"},
    # gates.csv: manual gates and due dates. (block, gate) -> (status or "", date). Dates are
    # days relative to AS_OF; a negative number is in the past.
    "gate_rows": {
        "*": {"tb_bringup": ("done", -60), "features_tested": ("", 18), "code_cov": ("", 18),
              "func_cov": ("", 18), "no_critical": ("", 18), "signoff": ("not_started", 20)},
        "ddr_ctrl": {"code_cov": ("", 4), "no_critical": ("", 5), "signoff": ("not_started", 20)},
        "pcie_ctrl": {"func_cov": ("", 6), "no_critical": ("", 3)},
        "usb3_ctrl": {"tb_bringup": ("done", -45)},
        "io_mux": {"signoff": ("in_progress", 9)},
    },
    "triage": {"rows": 48, "start_hours": 34, "end_hours": 11, "waiting": 3},
    # members.csv: the team roster. Skills are separated by semicolons.
    # Engineer tracking samples (goals, blockers, leave, pulse). Dates are days from AS_OF.
    "tracking": {
        "goals": [("Asha", "Close DDR ECC verification plan", 60, 18, "at_risk", "Double-bit ECC blocked on RTL fix"),
                  ("Asha", "Mentor Elif on DDR PHY training", 70, 40, "on_track", ""),
                  ("Ben", "PCIe Gen4 link training sign-off", 45, 10, "at_risk", "LTSSM recovery hangs"),
                  ("Ben", "USB3 LPM coverage to 95%", 85, 18, "on_track", ""),
                  ("Chen", "Coherency stress suite", 100, -5, "done", ""),
                  ("Chen", "Learn emulation flow", 50, 30, "on_track", ""),
                  ("Dana", "Secure boot verification", 90, 12, "on_track", ""),
                  ("Elif", "u_ddr1 regression green", 40, 7, "at_risk", ""),
                  ("Elif", "Formal for DDR refresh FSM", 20, -3, "on_track", "")],
        "blockers": [("Elif", "RTL fix", -16, None, "DV-101 ECC decoder fix not delivered"),
                     ("Ben", "License wait", -20, -17, "VIP license pool exhausted"),
                     ("Asha", "Compute queue", -6, None, "Overnight farm queue over 10h"),
                     ("Chen", "Spec question", -12, -9, "Snoop filter eviction rule unclear")],
        "leave": [("Dana", -11, -7, "Annual leave"), ("Chen", 10, 14, "Annual leave"), ("Ben", -2, -2, "Sick day")],
        "pulse_story": {"Asha": (4, 2, 3, +0.15, 0, -0.05), "Ben": (3, 3, 3, 0, -0.1, +0.1), "Chen": (3, 1, 4, 0, 0, 0.05),
                        "Dana": (2, 1, 4, 0, 0, 0), "Elif": (3, 2, 4, 0, +0.3, -0.25)},
    },
    "members": [("Asha", "DV lead, memory subsystem", "UVM:3; formal:2; DDR protocols:3", 40),
                ("Ben", "Senior DV engineer", "UVM:3; PCIe:3; USB:2; formal:1", 40),
                ("Chen", "DV engineer, CPU subsystem", "UVM:2; coherency:3; emulation:1", 40),
                ("Dana", "DV engineer, platform", "UVM:2; security:3; low power:2", 32),
                ("Elif", "DV engineer", "UVM:2; DDR protocols:1; formal:1", 40)],
    "worklog": {"unplanned_rise": True},
    # (block, test) -> (signature index, only this instance or None)
    "sticky": {("ddr_ctrl", "ecc_double_bit"): (0, "u_ddr1"), ("pcie_ctrl", "completion_timeout"): (0, None)},
    "flaky": {("noc_fabric", "deadlock_stress"): 0.45, ("usb3_ctrl", "u1_u2_lpm"): 0.3,
              ("ddr_ctrl", "phy_calib"): 0.35, ("cpu_cluster", "multi_core_sync"): 0.25},
    "bugs": [
        # id, block, severity, status, opened (days before AS_OF), closed (days before) or None, title
        ("DV-101", "ddr_ctrl", "S1", "open", 9, None, "ECC decoder does not flag double-bit errors on burst chop"),
        ("DV-102", "pcie_ctrl", "S1", "open", 6, None, "Completion timeout leaves non-posted queue blocked"),
        ("DV-103", "ddr_ctrl", "S2", "open", 12, None, "tRFC not honoured after self-refresh exit at 3200 MT/s"),
        ("DV-104", "pcie_ctrl", "S2", "fixed", 10, None, "LTSSM hangs in Recovery.RcvrLock after speed change"),
        ("DV-105", "noc_fabric", "S2", "open", 4, None, "Responses reorder across VCs under QoS starvation"),
        ("DV-106", "sec_crypto", "S2", "fixed", 8, None, "Tamper alert delayed by one clock domain crossing"),
        ("DV-107", "usb3_ctrl", "S2", "open", 3, None, "U2 exit latency exceeds spec when LPM and remote wake overlap"),
        ("DV-108", "cpu_cluster", "S2", "closed", 30, 18, "Snoop filter evicts dirty line without writeback"),
        ("DV-109", "dma_engine", "S2", "closed", 26, 15, "Chained descriptor drops last beat on 4KB boundary"),
        ("DV-110", "ddr_ctrl", "S1", "closed", 40, 20, "Read data corruption with bank group interleave"),
        ("DV-111", "pcie_ctrl", "S1", "closed", 33, 22, "MSI-X table writes ignored after function level reset"),
        ("DV-112", "cpu_cluster", "S3", "open", 7, None, "PMU counter overflow interrupt fires one event late"),
        ("DV-113", "noc_fabric", "S3", "open", 11, None, "Decode error response returns wrong ID width"),
        ("DV-114", "ddr_ctrl", "S3", "open", 5, None, "Power-down entry blocked by idle refresh counter"),
        ("DV-115", "usb3_ctrl", "S3", "fixed", 9, None, "Isochronous packet counter wraps early"),
        ("DV-116", "sec_crypto", "S3", "open", 2, None, "Key ladder status register reads stale value"),
        ("DV-117", "dma_engine", "S3", "open", 6, None, "Abort status not cleared on channel re-enable"),
        ("DV-118", "pcie_ctrl", "S3", "open", 1, None, "AER header log captures wrong TLP prefix"),
        ("DV-119", "io_mux", "S3", "closed", 21, 19, "mux4to1 missing default branch infers a latch"),
        ("DV-120", "io_mux", "S4", "closed", 21, 19, "Pinmux register reset value differs from spec table"),
        ("DV-121", "cpu_cluster", "S4", "open", 4, None, "Debug halt reason code undocumented value 0x7"),
        ("DV-122", "noc_fabric", "S4", "closed", 18, 12, "QoS register field naming mismatch"),
    ],
    "history_bugs": 24,
    "config": {
        "project": "Orion SoC",
        "current_milestone": "DV 0.8",
        "milestones": [
            {"name": "DV 0.5", "date": "2026-10-16",
             "criteria": {"min_pass_rate": 0.70, "coverage_target_scale": 0.5,
                          "max_unresolved_bugs": {"S1": 3}, "min_testplan_written": 0.8}},
            {"name": "DV 0.8", "date": "2026-12-11",
             "criteria": {"min_pass_rate": 0.95, "coverage_target_scale": 0.9,
                          "max_unresolved_bugs": {"S1": 0, "S2": 5}, "min_testplan_written": 0.95,
                          "min_testplan_passing": 0.8}},
            {"name": "DV 1.0", "date": "2027-02-05",
             "criteria": {"min_pass_rate": 0.98, "coverage_target_scale": 1.0,
                          "max_unresolved_bugs": {"S1": 0, "S2": 0, "S3": 3}, "min_testplan_written": 1.0,
                          "min_testplan_passing": 1.0}},
        ],
    },
}

LYRA = {
    "folder": "lyra_soc", "seed": 7311, "runs": 21, "seeds_per_test": 3, "maturity": 0.8,
    "blocks": {
        "cpu_cluster": dict(tests=["smoke_boot", "cache_coherency", "irq_routing", "dvfs_switch", "secure_world_entry"],
                            start=0.08, floor=0.01, timeout_share=0.1, lag=0.4,
                            features=["Boot and reset", "Coherency", "Power states"],
                            sigs=["[COH_SCB] snoop response mismatch line=<HEX> exp=<HEX> act=<HEX>"]),
        "gpu_core": dict(tests=["shader_alu", "texture_fetch", "raster_tiles", "compute_dispatch", "mmu_fault"],
                         start=0.18, floor=0.03, timeout_share=0.35, lag=2.2,
                         features=["Shader", "Texture", "Rasterizer", "Memory"],
                         sigs=["[GPU_SCB] pixel mismatch tile=<N> x=<N> y=<N>", TIMEOUT_SIG]),
        "isp_pipeline": dict(tests=["bayer_demosaic", "auto_white_balance", "hdr_merge", "lens_shading", "scaler_bypass"],
                             start=0.12, floor=0.01, timeout_share=0.1, lag=1.2,
                             features=["Front end", "Color", "HDR", "Output"],
                             sigs=["[ISP_REF] frame CRC mismatch frame=<N> exp=<HEX> act=<HEX>"]),
        "lpddr5_ctrl": dict(tests=["init_training", "wck_sync", "refresh_per_bank", "link_ecc", "dvfsc_switch"],
                            start=0.15, floor=0.02, timeout_share=0.2, lag=1.6,
                            features=["Training", "Refresh", "Link ECC"],
                            sigs=["[LP5_TIMING] tWCKPRE violated by <N> cycles"]),
        "mipi_csi": dict(tests=["lane_deskew", "virtual_channels", "crc_error_inject", "ulps_entry_exit"],
                         start=0.10, floor=0.0, timeout_share=0.1, lag=0.5,
                         features=["PHY", "Protocol"],
                         sigs=["[CSI_PKT] ECC header error not reported vc=<N>"]),
        "pmu": dict(tests=["power_domain_seq", "retention_save_restore", "wakeup_sources", "brownout"],
                    start=0.10, floor=0.0, timeout_share=0.1, lag=0.3, small=True,
                    features=["Sequencing", "Wakeup"],
                    sigs=["[PMU_SEQ] domain <N> isolation released before power good"]),
    },
    "subsystems": {"cpu_ss": ["cpu_cluster", "pmu"], "multimedia_ss": ["gpu_core", "isp_pipeline", "mipi_csi"],
                   "memory_ss": ["lpddr5_ctrl"]},
    "late_tests": {("gpu_core", "mmu_fault"): 9, ("isp_pipeline", "hdr_merge"): 4},
    "gate_rows": {
        "*": {"tb_bringup": ("done", -80), "features_tested": ("", 10), "code_cov": ("", 10),
              "func_cov": ("", 10), "no_critical": ("", 10), "signoff": ("in_progress", 13)},
        "gpu_core": {"func_cov": ("", 5)},
        "pmu": {"signoff": ("done", -2)},
        "mipi_csi": {"signoff": ("done", -1)},
    },
    "triage": {"rows": 30, "start_hours": 14, "end_hours": 8, "waiting": 1},
    "tracking": {
        "goals": [("Farah", "CPU DV 1.0 sign-off", 80, 8, "on_track", ""), ("Gus", "GPU functional coverage to 95%", 65, 6, "at_risk", ""),
                  ("Hana", "LPDDR5 link ECC closure", 90, 10, "on_track", "")],
        "blockers": [("Gus", "Compute queue", -4, None, "Emulation slot booked out")],
        "leave": [("Hana", 3, 7, "Conference")],
        "pulse_story": {"Farah": (3, 1, 4, 0, 0, 0), "Gus": (4, 2, 3, 0.1, 0.1, -0.1), "Hana": (3, 1, 4, 0, 0, 0)},
    },
    "members": [("Farah", "Senior DV engineer, CPU", "UVM:3; formal:2", 40),
                ("Gus", "DV lead, multimedia", "UVM:3; image pipelines:3; emulation:2", 40),
                ("Hana", "DV engineer, memory", "UVM:2; LPDDR5:3", 40)],
    "worklog": {"unplanned_rise": False},
    # pmu has no owner yet, so it shows as unassigned.
    "owners": [("Farah", "cpu_cluster"), ("Gus", "multimedia_ss"), ("Hana", "memory_ss"),
               ("Hana", "isp_pipeline")],
    "sticky": {},
    "flaky": {("gpu_core", "compute_dispatch"): 0.15},
    "bugs": [
        ("LY-201", "gpu_core", "S2", "open", 5, None, "Compute dispatch hangs when workgroup size is 1024"),
        ("LY-202", "lpddr5_ctrl", "S2", "fixed", 8, None, "Link ECC syndrome dropped during DVFSC switch"),
        ("LY-203", "isp_pipeline", "S3", "open", 4, None, "HDR merge clips highlights one LSB early"),
        ("LY-204", "gpu_core", "S3", "open", 3, None, "MMU fault address register misses upper bits"),
        ("LY-205", "pmu", "S4", "open", 2, None, "Wakeup source status bits not sticky as documented"),
        ("LY-206", "cpu_cluster", "S1", "closed", 26, 9, "Secure world entry leaks non-secure cache lines"),
        ("LY-207", "mipi_csi", "S2", "closed", 19, 11, "Lane deskew fails with 4-lane, 2.5 Gbps"),
    ],
    "history_bugs": 40,
    "config": {
        "project": "Lyra SoC",
        "current_milestone": "DV 1.0",
        "settings": {"intermittent_window": 10, "bug_trend_weeks": 12},
        "subsystems": None,
        "milestones": [
            {"name": "DV 0.8", "date": "2026-10-30",
             "criteria": {"min_pass_rate": 0.90, "coverage_target_scale": 0.9,
                          "max_unresolved_bugs": {"S1": 0, "S2": 5}, "min_testplan_passing": 0.8}},
            {"name": "DV 1.0", "date": "2026-12-04",
             "criteria": {"min_pass_rate": 0.97, "coverage_target_scale": 0.98,
                          "max_unresolved_bugs": {"S1": 0, "S2": 1}, "min_testplan_written": 1.0,
                          "min_testplan_passing": 0.95}},
        ],
    },
}

NOVA = {
    "folder": "nova_io_hub", "seed": 99, "runs": 10, "seeds_per_test": 4, "maturity": 0.6,
    "blocks": {
        "i2c_ctrl": dict(tests=["std_mode", "fast_mode_plus", "clock_stretch", "arbitration_loss"],
                         start=0.06, floor=0.0, timeout_share=0.0, lag=0, small=True,
                         features=["Protocol", "Multi-master"], sigs=["[I2C_MON] NACK not detected addr=<HEX>"]),
        "spi_ctrl": dict(tests=["mode0_3", "quad_io", "cs_gap_timing"],
                         start=0.05, floor=0.0, timeout_share=0.0, lag=0, small=True,
                         features=["Modes", "Timing"], sigs=["[SPI_SCB] MISO data mismatch byte=<N>"]),
        "uart": dict(tests=["baud_sweep", "parity_errors", "flow_control"],
                     start=0.04, floor=0.0, timeout_share=0.0, lag=0, small=True,
                     features=["Framing", "Flow control"], sigs=["[UART_CHK] framing error not flagged"]),
        "gpio_mux": dict(tests=["mux4to1_exhaustive", "irq_edge_level", "debounce"],
                         start=0.05, floor=0.0, timeout_share=0.0, lag=0, small=True,
                         features=["Pin mux", "Interrupts"], sigs=["[MUX_CHK] ow mismatch s=<N> i=<HEX> exp=<N> act=<N>"]),
    },
    "subsystems": {"serial_ss": ["i2c_ctrl", "spi_ctrl", "uart"], "pin_ss": ["gpio_mux"]},
    "gate_rows": {"*": {"tb_bringup": ("done", -50), "signoff": ("done", -1)},
                  "uart": {"signoff": ("in_progress", 3)}},
    "sticky": {},
    "flaky": {},
    "bugs": [("NV-11", "spi_ctrl", "S3", "closed", 15, 6, "Quad IO turnaround cycle count off by one"),
             ("NV-12", "uart", "S4", "open", 3, None, "Baud divisor register description has a typo")],
    "history_bugs": 9,
    "config": {
        "project": "Nova IO Hub",
        "current_milestone": "DV 1.0",
        "files": {"regression": "nightly_results.csv"},
        "subsystems": None,
        "milestones": [
            {"name": "DV 1.0", "date": "2026-11-27",
             "criteria": {"min_pass_rate": 0.97, "coverage_target_scale": 0.97,
                          "max_unresolved_bugs": {"S1": 0, "S2": 0}, "min_testplan_passing": 0.95}},
        ],
    },
}


# --------------------------------------------------------------------------- generation

def regression_rows(spec, rng):
    rows, n = [], spec["runs"]
    ss_of = {b: ss for ss, blocks in spec.get("subsystems", {}).items() for b in blocks}
    for r in range(n):
        date = AS_OF - dt.timedelta(days=n - 1 - r)
        run_id = f"nightly_{date:%m%d}"
        progress = r / max(1, n - 1)
        for block, b in spec["blocks"].items():
            p_block = b["floor"] + (b["start"] - b["floor"]) * (1 - progress) ** 1.6
            for test in b["tests"]:
                if r < spec.get("late_tests", {}).get((block, test), 0):
                    continue
                for inst in spec.get("instances", {}).get(block, [block]):
                    sticky = spec["sticky"].get((block, test))
                    if sticky and sticky[1] not in (None, inst):
                        sticky = None
                    p = min(0.95, spec["flaky"].get((block, test), p_block) * spec.get("instance_weight", {}).get(inst, 1))
                    for _ in range(spec["seeds_per_test"]):
                        seed = rng.randrange(1, 2**31)
                        hier = [ss_of[block], inst] if spec.get("hierarchy_in_csv") else []
                        if not (sticky or rng.random() < p):
                            rows.append([run_id, date, block, test, seed, "PASS", round(rng.uniform(40, 900), 1), "", *hier])
                            continue
                        if rng.random() < 0.03:
                            status, sig = "ERROR", CRASH_SIG
                        else:
                            sig = b["sigs"][sticky[0]] if sticky else rng.choice(b["sigs"])
                            timeout = "PH_TIMEOUT" in sig or rng.random() < b["timeout_share"] * 0.3
                            status, sig = ("TIMEOUT", TIMEOUT_SIG) if timeout else ("FAIL", sig)
                        rows.append([run_id, date, block, test, seed, status,
                                     3600.0 if status == "TIMEOUT" else round(rng.uniform(30, 600), 1), sig, *hier])
    return rows


def coverage_rows(spec, rng):
    """One coverage snapshot per week, closing toward each block's final number."""
    snapshots = max(2, spec["runs"] // 7 + 1)
    rows = []
    for block, b in spec["blocks"].items():
        scale = 0.2 if b.get("small") else 1.0
        for metric, target in METRIC_TARGETS.items():
            total = max(8, int(METRIC_SIZES[metric] * scale * rng.uniform(0.6, 1.4)))
            extra = 1.6 if metric in ("functional", "toggle") else 1.0
            final = 100.0 if b["lag"] == 0 else min(
                100.0, target - b["lag"] * extra * rng.uniform(0.3, 1.3) + rng.uniform(-0.5, 1.8))
            weekly_gain = rng.uniform(0.8, 2.2) * (2.2 if metric == "functional" else 1.0) * (0.4 if b["lag"] == 0 else 1)
            for k in range(snapshots - 1, -1, -1):
                pct = max(35.0, final - weekly_gain * k)
                rows.append([AS_OF - dt.timedelta(days=7 * k), block, metric, round(total * pct / 100), total, target])
    return rows


def bug_rows(spec, rng):
    bugs = list(spec["bugs"])
    prefix = bugs[0][0].split("-")[0]
    for i in range(spec["history_bugs"]):
        block = rng.choice(list(spec["blocks"]))
        opened = rng.randint(28, 80)
        bugs.append((f"{prefix}-{40 + i}", block, rng.choice(["S2", "S3", "S3", "S4"]), "closed", opened,
                     max(1, opened - rng.randint(4, 25)), f"{block.replace('_', ' ')} issue found in early bring-up"))
    rows = [[bid, title, block, sev, status, AS_OF - dt.timedelta(days=o),
             AS_OF - dt.timedelta(days=c) if c is not None else ""]
            for bid, block, sev, status, o, c, title in bugs]
    return sorted(rows, key=lambda r: (len(r[0]), r[0]))


def testplan_rows(spec, rng):
    milestones = [m["name"] for m in spec["config"]["milestones"]]
    rows, n = [], 1
    for block, b in spec["blocks"].items():
        maturity = 1 - b["lag"] / 12 + spec["maturity"]
        for feature in b["features"]:
            for k in range(rng.randint(3, 6)):
                idx = min(len(milestones) - 1, k * len(milestones) // 6)
                bias = 0.3 - 0.65 * idx / max(1, len(milestones) - 1) if len(milestones) > 1 else 0.0
                score = rng.random() * 0.5 + maturity * 0.5 + bias
                status = "passing" if score > 0.62 else "written" if score > 0.42 else "planned"
                test = rng.choice(b["tests"]) if status != "planned" else ""
                rows.append([f"TP-{n:03d}", block, feature, f"{feature} scenario {k + 1}", milestones[idx], status, test])
                n += 1
    return rows


def testplan_history(plan, rng):
    """Dated status changes that end at each item's current status, over the last 10 weeks."""
    first = AS_OF - dt.timedelta(days=70)
    span = (AS_OF - first).days
    rows = []
    for item_id, *_, status, _test in plan:
        if status == "planned":
            continue
        # Mature items were written early; later ones crowd toward the present.
        written = first + dt.timedelta(days=int(span * rng.random() ** 0.7 * 0.85))
        rows.append([written, item_id, "written"])
        if status == "passing":
            left = (AS_OF - written).days
            rows.append([written + dt.timedelta(days=max(1, int(left * rng.uniform(0.2, 1.0)))), item_id, "passing"])
    return sorted(rows)


def owner_targets(folder):
    """Weekly plan per owner: share of their tests expected to pass at each week's end."""
    import socdash  # the sample targets are sized from each owner's test count
    data = socdash.load(folder)
    tree = socdash.regression_tree(data)
    plan = [0.62, 0.72, 0.8, 0.87, 0.93, 0.97]
    rows = []
    for o in tree["owners"]["list"]:
        if o["owner"] == socdash.UNASSIGNED:
            continue
        weeks = tree["weeks"]
        for k, wk in enumerate(weeks):
            frac = plan[min(len(plan) - 1, len(plan) - len(weeks) + k)]
            rows.append([o["owner"], wk["end"], round(o["tests"] * frac)])
    return rows


def write_csv(path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def gate_rows(spec):
    rows = []
    for block in spec["blocks"]:
        merged = {**spec["gate_rows"].get("*", {}), **spec["gate_rows"].get(block, {})}
        for gate, (status, days) in merged.items():
            rows.append([block, gate, status, AS_OF + dt.timedelta(days=days), ""])
    return rows


def triage_rows(spec, rng):
    """Failures and when a root cause was assigned; triage gets faster over six weeks."""
    t = spec["triage"]
    span = 42
    rows = []
    for k in range(t["rows"]):
        day = span * k / t["rows"]
        block = rng.choice(list(spec["blocks"]))
        failed = dt.datetime.combine(AS_OF - dt.timedelta(days=span - day), dt.time(2, 0)) + dt.timedelta(minutes=rng.randint(0, 300))
        typical = t["start_hours"] + (t["end_hours"] - t["start_hours"]) * k / t["rows"]
        hours = max(0.5, rng.lognormvariate(0, 0.55) * typical)
        done = failed + dt.timedelta(hours=hours)
        rows.append([f"TRI-{k + 1:03d}", block, rng.choice(spec["blocks"][block]["sigs"]),
                     failed.strftime("%Y-%m-%d %H:%M"), done.strftime("%Y-%m-%d %H:%M")])
    for k in range(t["waiting"]):  # still waiting for a root cause
        block = rng.choice(list(spec["blocks"]))
        failed = dt.datetime.combine(AS_OF - dt.timedelta(days=k + 1), dt.time(3, 10))
        rows.append([f"TRI-{t['rows'] + k + 1:03d}", block, rng.choice(spec["blocks"][block]["sigs"]),
                     failed.strftime("%Y-%m-%d %H:%M"), ""])
    return rows


PLANNED = ["coverage closure", "test development", "testplan review"]
UNPLANNED = ["regression firefighting", "design team support", "license or compute wait", "tool issues"]


def worklog_rows(spec, rng):
    """Hours per person per week, split into planned and unplanned work by label."""
    people = sorted({o for o, _ in spec["owners"]})
    rows = []
    for w in range(5, -1, -1):
        end = AS_OF - dt.timedelta(days=7 * w)
        rise = spec["worklog"]["unplanned_rise"] and w <= 1
        for person in people:
            unplanned = rng.uniform(5, 10) + (rng.uniform(5, 9) if rise else 0)
            planned = max(10, 38 - unplanned + rng.uniform(-3, 3))
            for label, share in zip(PLANNED, (0.55, 0.35, 0.10)):
                rows.append([end, person, "planned", label, round(planned * share, 1)])
            shares = (0.45, 0.25, 0.2, 0.1) if rise else (0.3, 0.35, 0.2, 0.15)
            for label, share in zip(UNPLANNED, shares):
                rows.append([end, person, "unplanned", label, round(unplanned * share, 1)])
    return rows


def activity_rows(spec, rng):
    """Twelve weeks of per-person activity: tests and assertions added, bugs found, failures
    debugged, merge requests merged, coverage points gained, reviews given and review wait."""
    rng = random.Random(spec["seed"] * 7 + 1)  # its own stream, so other sample files stay put
    people = sorted({o for o, _ in spec["owners"]})
    rows = []
    for i, person in enumerate(people):
        pace = 0.75 + 0.1 * (i % 4)  # people work at different, steady paces
        for w in range(11, -1, -1):
            end = AS_OF - dt.timedelta(days=7 * w)
            wave = 1 + 0.25 * ((w + i) % 3 - 1)
            rows.append([end, person,
                         round(rng.uniform(6, 13) * pace * wave), round(rng.uniform(3, 11) * pace * wave),
                         rng.randint(1, 5), round(rng.uniform(10, 20) * pace), rng.randint(2, 7),
                         round(rng.uniform(0.2, 2.4) * pace * wave, 1), rng.randint(1, 7), round(rng.uniform(4, 30), 1)])
    return rows


def tracking_files(spec, out):
    """goals.csv, blockers.csv, leave.csv and pulse.csv for the sample team."""
    t = spec["tracking"]
    rng = random.Random(spec["seed"] * 11 + 3)
    day = lambda n: AS_OF + dt.timedelta(days=n)
    write_csv(out / "goals.csv", ["owner", "goal", "progress", "due", "status", "note"],
              [[o, g, p, day(d), st, n] for o, g, p, d, st, n in t["goals"]])
    write_csv(out / "blockers.csv", ["owner", "reason", "start", "end", "note"],
              [[o, r, day(a), day(b) if b is not None else "", n] for o, r, a, b, n in t["blockers"]])
    write_csv(out / "leave.csv", ["owner", "start", "end", "note"], [[o, day(a), day(b), n] for o, a, b, n in t["leave"]])
    rows = []
    for person, (wl, bl, cf, dwl, dbl, dcf) in sorted(t["pulse_story"].items()):
        for w in range(7, -1, -1):  # eight weekly check-ins drifting toward the story
            k = 7 - w
            vals = [wl + dwl * k + rng.uniform(-0.6, 0.6), bl + dbl * k + rng.uniform(-0.6, 0.6), cf + dcf * k + rng.uniform(-0.6, 0.6)]
            rows.append([AS_OF - dt.timedelta(days=7 * w), person] + [max(1, min(5, round(v))) for v in vals])
    write_csv(out / "pulse.csv", ["week_end", "owner", "workload", "blockers", "confidence"], rows)


def checkin_rows(spec, out):
    """Check-ins (merge requests) that line up with the regression history: fixes land just
    before tests start passing, some routine changes coincide with new failures, a few close
    bugs, and the rest is everyday work on each person's IPs."""
    import socdash
    rng = random.Random(spec["seed"] * 17 + 9)
    data = socdash.load(out)
    order, status = socdash.test_status_by_run(data)
    dates = [d for _, d in order]
    owner_of = socdash.owner_lookup(data["owners"])
    mine = {}
    for (ss, mod, inst, test) in status:
        mine.setdefault(owner_of(ss, mod, inst, test), set()).add((mod, inst))
    people = sorted(p for p in mine if p != socdash.UNASSIGNED)
    project = spec["folder"].replace("_", "-")
    rows, n = [], [1200]

    def add(who, day, ips, title, kind, tests="", fixes=""):
        n[0] += rng.randint(1, 4)
        when = dt.datetime.combine(day, dt.time(rng.randint(9, 18), rng.choice([0, 15, 30, 45])))
        rows.append([f"!{n[0]}", who, when.strftime("%Y-%m-%d %H:%M"), ";".join(ips), title,
                     f"https://gitlab.example.com/{project}/dv/-/merge_requests/{n[0]}", kind, tests, fixes])

    for (ss, mod, inst, test), st in sorted(status.items()):
        who = owner_of(ss, mod, inst, test)
        if who == socdash.UNASSIGNED:
            continue
        for i in range(1, len(dates)):
            a, b = st.get(i - 1), st.get(i)
            if a not in (None, "PASS") and b == "PASS" and rng.random() < 0.6:
                add(who, dates[i], [f"{mod}/{inst}"], f"Fix {test} on {inst}: correct scoreboard expectation",
                    rng.choice(["test", "tb"]), tests=test)
            elif a == "PASS" and b not in (None, "PASS") and rng.random() < 0.3:
                add(who, dates[i], [f"{mod}/{inst}"], f"Rework {test} stimulus for new {inst} config", "test", tests=test)
    for b in data["bugs"]:
        if b["closed"] and dates[0] <= b["closed"] <= dates[-1]:
            who = b.get("owner") or owner_of(data["config"]["block_subsystem"].get(b["block"], ""), b["block"])
            if who in people:
                inst = next((i for m, i in sorted(mine[who]) if m == b["block"]), b["block"])
                add(who, b["closed"] - dt.timedelta(days=1), [f"{b['block']}/{inst}"], f"Verify fix for {b['id']} and add directed test",
                    "tb", fixes=b["id"])
    span = (dates[-1] - dates[0]).days + 14
    for who in people:
        areas = sorted(mine[who])
        for k in range(span):
            day = dates[-1] - dt.timedelta(days=k)
            if day.weekday() >= 5 or rng.random() < 0.45:
                continue
            mod, inst = rng.choice(areas)
            kind = rng.choice(["test", "test", "tb", "env", "doc"])
            title = {"test": f"Add {mod} coverage test", "tb": f"{inst} agent: tidy sequences", "env": "Regression farm: bump seed count",
                     "doc": f"Update {mod} testplan notes"}[kind]
            add(who, day, [f"{mod}/{inst}" if kind != "env" else mod], title, kind)
    for who in people[:2]:  # made after the cut-off on the last run's day: not in a nightly run yet
        mod, inst = sorted(mine[who])[0]
        n[0] += rng.randint(1, 4)
        when = dt.datetime.combine(dates[-1], dt.time(rng.randint(20, 22), rng.choice([0, 15, 30, 45])))
        rows.append([f"!{n[0]}", who, when.strftime("%Y-%m-%d %H:%M"), f"{mod}/{inst}", f"{inst} agent: tidy sequences",
                     f"https://gitlab.example.com/{project}/dv/-/merge_requests/{n[0]}", "tb", "", ""])
    if len(people) > 3:  # one person has gone quiet this week, for the lead brief to notice
        quiet_from = (dates[-1] - dt.timedelta(days=5)).isoformat()
        rows = [r for r in rows if not (r[1] == people[3] and r[2] >= quiet_from)]
    rows.sort(key=lambda r: r[2])
    return rows


def bug_people(spec, bugs):
    """Who filed each bug, and a few closed ones turned out rejected or duplicate."""
    rng = random.Random(spec["seed"] * 13 + 5)
    people = sorted({o for o, _ in spec["owners"]})
    out = []
    for row in bugs:
        reporter = rng.choice(people)
        resolution = "valid"
        if row[4] == "closed" and rng.random() < 0.18:
            resolution = rng.choice(["rejected", "duplicate"])
        out.append(row + [reporter, resolution])
    return out


def write_project(spec):
    rng = random.Random(spec["seed"])
    out = ROOT / spec["folder"]
    out.mkdir(parents=True, exist_ok=True)
    files = {"regression": "regression_runs.csv", "coverage": "coverage.csv", "bugs": "bugs.csv",
             "testplan": "testplan.csv", **spec["config"].get("files", {})}
    header = ["run_id", "date", "block", "test", "seed", "status", "duration_s", "signature"]
    if spec.get("hierarchy_in_csv"):
        header += ["subsystem", "instance"]
    write_csv(out / files["regression"], header, regression_rows(spec, rng))
    write_csv(out / files["coverage"], ["date", "block", "metric", "covered", "total", "target_pct"],
              coverage_rows(spec, rng))
    bugs, bug_header = bug_rows(spec, rng), ["id", "title", "block", "severity", "status", "opened", "closed"]
    if spec.get("bug_owner"):
        bug_header.append("owner")
        bugs = [row + [spec["bug_owner"].get(row[0], "")] for row in bugs]
    if spec.get("owners") and spec.get("tracking"):
        bug_header += ["reporter", "resolution"]
        bugs = bug_people(spec, bugs)
    write_csv(out / files["bugs"], bug_header, bugs)
    plan = testplan_rows(spec, rng)
    write_csv(out / files["testplan"], ["id", "block", "feature", "item", "milestone", "status", "test"], plan)
    write_csv(out / "testplan_history.csv", ["date", "id", "status"], testplan_history(plan, rng))
    config = dict(spec["config"])
    if "subsystems" in config:  # projects without hierarchy columns group blocks here instead
        config["subsystems"] = spec["subsystems"]
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    if spec.get("owners"):
        write_csv(out / "owners.csv", ["owner", "scope"], spec["owners"])
        write_csv(out / "owner_targets.csv", ["owner", "week_end", "target_passing"], owner_targets(out))
    if spec.get("gate_rows"):
        write_csv(out / "gates.csv", ["block", "gate", "status", "date", "note"], gate_rows(spec))
    if spec.get("triage"):
        write_csv(out / "triage.csv", ["id", "block", "signature", "failed_at", "triaged_at"], triage_rows(spec, rng))
    if spec.get("owners") and spec.get("worklog"):
        if spec.get("members"):
            write_csv(out / "members.csv", ["name", "role", "skills", "capacity_hours"], spec["members"])
        write_csv(out / "engineer_activity.csv", ["week_end", "owner", "tests_added", "assertions_added",
                                                  "bugs_found", "fails_debugged", "mrs_merged",
                                                  "coverage_gained", "reviews_given", "review_wait_hours"], activity_rows(spec, rng))
        if spec.get("tracking"):
            tracking_files(spec, out)
            write_csv(out / "checkins.csv", ["id", "owner", "time", "ips", "title", "link", "kind", "tests", "fixes"],
                      checkin_rows(spec, out))
    if spec.get("worklog") and spec.get("owners"):
        write_csv(out / "worklog.csv", ["week_end", "owner", "kind", "label", "hours"], worklog_rows(spec, rng))
    print(f"Wrote {out}")


if __name__ == "__main__":
    for project in (ORION, LYRA, NOVA):
        write_project(project)
