"""Tests for socdash.py. Run with: python3 -m unittest -v test_socdash"""
import csv
import json
import shutil
import tempfile
import sys
import unittest
from pathlib import Path

import socdash

HERE = Path(__file__).resolve().parent
ORION = HERE / "projects" / "orion_soc"

PASS_LOG = """\
UVM_INFO @ 0: reporter [RNTST] Running test mux4to1_exhaustive...
+ntb_random_seed=12345
--- UVM Report Summary ---
UVM_INFO :   42
UVM_WARNING :    0
UVM_ERROR :    0
UVM_FATAL :    0
CPU Time:     12.500 seconds;
"""

FAIL_LOG = """\
+UVM_TESTNAME=ecc_double_bit +ntb_random_seed=99
UVM_ERROR /tb/ecc_sb.sv(88) @ 15400 ns: uvm_test_top.env.sb [ECC_CHK] double-bit error not flagged addr=0x1f40
UVM_ERROR /tb/ecc_sb.sv(88) @ 15800 ns: uvm_test_top.env.sb [ECC_CHK] double-bit error not flagged addr=0x2000
--- UVM Report Summary ---
UVM_ERROR :    2
UVM_FATAL :    0
"""

TIMEOUT_LOG = """\
+UVM_TESTNAME=completion_timeout
UVM_FATAL /uvm/base/uvm_phase.svh(1491) @ 9200000000 ps: reporter [PH_TIMEOUT] Explicit timeout of 9200000000 hit, indicating a probable testbench issue
--- UVM Report Summary ---
UVM_ERROR :    0
UVM_FATAL :    1
"""

CRASH_LOG = "+UVM_TESTNAME=link_up_gen4\nSegmentation fault (core dumped)\n"


class ParseLogTest(unittest.TestCase):
    def test_pass(self):
        r = socdash.parse_log(PASS_LOG)
        self.assertEqual((r["test"], r["seed"], r["status"], r["duration_s"], r["signature"]),
                         ("mux4to1_exhaustive", "12345", "PASS", "12.500", ""))

    def test_fail_uses_first_error_with_numbers_normalized(self):
        r = socdash.parse_log(FAIL_LOG)
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["test"], "ecc_double_bit")
        self.assertEqual(r["signature"], "[ECC_CHK] double-bit error not flagged addr=<HEX>")

    def test_timeout(self):
        r = socdash.parse_log(TIMEOUT_LOG)
        self.assertEqual(r["status"], "TIMEOUT")
        self.assertTrue(r["signature"].startswith("[PH_TIMEOUT] Explicit timeout of <N>"))

    def test_missing_summary_is_error(self):
        r = socdash.parse_log(CRASH_LOG)
        self.assertEqual(r["status"], "ERROR")


class CollectTest(unittest.TestCase):
    def test_collect_appends_rows_with_block_from_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp, "logs")
            (logs / "io_mux").mkdir(parents=True)
            (logs / "ddr_ctrl").mkdir()
            (logs / "io_mux" / "a.log").write_text(PASS_LOG)
            (logs / "ddr_ctrl" / "b.log").write_text(FAIL_LOG)
            out = Path(tmp, "runs.csv")
            self.assertEqual(socdash.collect(logs, "n1", "2026-11-21", out, None, "*.log"), 2)
            socdash.collect(logs, "n2", "2026-11-22", out, None, "*.log")
            with out.open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 4)
            self.assertEqual({(r["block"], r["status"]) for r in rows},
                             {("io_mux", "PASS"), ("ddr_ctrl", "FAIL")})


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.data = socdash.load(ORION)

    def test_intermittent_needs_both_outcomes(self):
        order = [("r1", None), ("r2", None), ("r3", None)]
        runs = [{"run_id": r, "block": "b", "test": "t", "status": s}
                for r, s in (("r1", "PASS"), ("r2", "FAIL"), ("r3", "PASS"))]
        runs += [{"run_id": r, "block": "b", "test": "solid", "status": "FAIL"} for r in ("r1", "r2", "r3")]
        out = socdash.intermittent_tests(runs, order)
        self.assertEqual([(t["test"], t["fails"]) for t in out], [("t", 1)])

    def test_any_failing_seed_fails_the_run(self):
        order = [("r1", None), ("r2", None)]
        runs = [{"run_id": "r1", "block": "b", "test": "t", "status": s} for s in ("FAIL", "PASS")]
        runs.append({"run_id": "r2", "block": "b", "test": "t", "status": "PASS"})
        self.assertEqual(socdash.intermittent_tests(runs, order)[0]["history"], ["FAIL", "PASS"])

    def test_signoff_counts_fixed_bugs_as_unresolved(self):
        config = {"milestones": [{"name": "M", "criteria": {"max_unresolved_bugs": {"S1": 0}}}]}
        bugs = [{"severity": "S1", "status": "fixed"}]
        self.assertFalse(socdash.signoff(config, 1.0, [], bugs, [])[0]["met"])
        bugs = [{"severity": "S1", "status": "closed"}]
        self.assertTrue(socdash.signoff(config, 1.0, [], bugs, [])[0]["met"])

    def test_signoff_testplan_includes_earlier_milestones(self):
        config = {"milestones": [{"name": "A", "criteria": {}},
                                 {"name": "B", "criteria": {"min_testplan_passing": 1.0}}]}
        plan = [{"milestone": "A", "status": "written"}, {"milestone": "B", "status": "passing"}]
        self.assertFalse(socdash.signoff(config, 1.0, [], [], plan)[1]["met"])

    def test_coverage_scale(self):
        cells = [{"block": "b", "metric": "line", "covered": 90, "total": 100, "target": 98}]
        config = {"milestones": [{"name": "lo", "criteria": {"coverage_target_scale": 0.9}},
                                 {"name": "hi", "criteria": {"coverage_target_scale": 1.0}}]}
        lo, hi = socdash.signoff(config, None, cells, [], [])
        self.assertTrue(lo["checks"][0]["ok"])
        self.assertFalse(hi["checks"][0]["ok"])

    def test_block_scopes_partition_the_whole(self):
        payload = socdash.build_payload(self.data)
        total = payload["scopes"]["all"]["trend"][-1]["total"]
        self.assertEqual(sum(payload["scopes"][b]["trend"][-1]["total"] for b in payload["blockList"]), total)


class BuildTest(unittest.TestCase):
    def test_build_writes_html_and_signoff_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "d.html")
            self.assertEqual(socdash.main(["build", "--data", str(ORION), "--out", str(out)]), 0)
            html = out.read_text()
            self.assertTrue(html.startswith("<!doctype html>"))
            self.assertNotIn("__SOCDASH_DATA__", html)
            # The sample project has not met DV 0.8, so CI gating must fail.
            self.assertEqual(socdash.main(["build", "--data", str(ORION), "--out", str(out),
                                           "--fail-on-signoff"]), 2)

    def test_bad_input_reports_file_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp, "data")
            shutil.copytree(ORION, data)
            p = data / "bugs.csv"
            lines = p.read_text().splitlines()
            lines[1] = lines[1].replace(",S", ",S9", 1)
            p.write_text("\n".join(lines) + "\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(data)
            self.assertIn("bugs.csv:2", str(ctx.exception))

    def test_script_tag_cannot_be_closed_by_data(self):
        payload = socdash.build_payload(socdash.load(ORION))
        payload["project"] = "x</script><b>"
        html = socdash.render(payload)
        self.assertEqual(html.count("</script>"), 2)


class MultiProjectTest(unittest.TestCase):
    def make_projects(self, tmp):
        root = Path(tmp, "projects")
        root.mkdir()
        for name in ("orion_soc", "lyra_soc", "nova_io_hub"):
            shutil.copytree(HERE / "projects" / name, root / name)
        (root / "not_a_project").mkdir()  # no config.json: ignored
        return root

    def test_discover_only_folders_with_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.make_projects(tmp)
            self.assertEqual([p.name for p in socdash.discover_projects(root)],
                             ["lyra_soc", "nova_io_hub", "orion_soc"])

    def test_build_all_writes_overview_and_one_page_per_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = self.make_projects(tmp), Path(tmp, "site")
            self.assertEqual(socdash.build_all(root, out, "Portfolio"), 0)
            self.assertEqual(sorted(p.name for p in out.iterdir()),
                             ["index.html", "lyra-soc-regression.html", "lyra-soc-team.html", "lyra-soc.html",
                              "nova-io-hub-regression.html", "nova-io-hub.html",  # no owners.csv, so no team page
                              "orion-soc-regression.html", "orion-soc-team.html", "orion-soc.html"])
            self.assertIn('"home":"index.html"', (out / "orion-soc.html").read_text())
            index = (out / "index.html").read_text()
            for name in ("Orion SoC", "Lyra SoC", "Nova IO Hub", "orion-soc.html"):
                self.assertIn(name, index)
            # Orion and Lyra have not met their current milestone.
            self.assertEqual(socdash.build_all(root, out, "Portfolio", fail_on_signoff=True), 2)

    def test_broken_project_is_reported_but_others_still_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, out = self.make_projects(tmp), Path(tmp, "site")
            (root / "lyra_soc" / "coverage.csv").unlink()
            self.assertEqual(socdash.build_all(root, out, "Portfolio"), 1)
            self.assertTrue((out / "orion-soc.html").exists())
            self.assertFalse((out / "lyra-soc.html").exists())
            self.assertIn("coverage.csv: file not found", (out / "index.html").read_text())

    def test_config_files_override_renames_inputs(self):
        data = socdash.load(HERE / "projects" / "nova_io_hub")  # uses nightly_results.csv
        self.assertTrue(data["runs"])
        self.assertEqual(data["config"]["files"]["regression"], "nightly_results.csv")

    def test_config_settings_reach_the_page(self):
        payload = socdash.build_payload(socdash.load(HERE / "projects" / "lyra_soc"))
        self.assertEqual(payload["window"], 10)
        self.assertEqual(len(payload["scopes"]["all"]["bugs"]["trend"]), 12)

    def test_config_errors(self):
        cases = [
            ({"files": {"regresion": "x.csv"}}, "unknown key(s) in \"files\": regresion"),
            ({"settings": {"window": 5}}, "unknown key(s) in \"settings\": window"),
            ({"current_milestone": "DV 2", "milestones": [{"name": "DV 1"}]}, "current_milestone 'DV 2'"),
            ({"milestones": [{"name": "A"}, {"name": "A"}]}, "unique"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "config.json")
            for config, message in cases:
                path.write_text(json.dumps(config))
                with self.assertRaises(socdash.InputError) as ctx:
                    socdash.load_config(path)
                self.assertIn(message, str(ctx.exception))
            path.write_text("{")
            with self.assertRaises(socdash.InputError):
                socdash.load_config(path)

    def test_project_name_defaults_to_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "my_chip", "config.json")
            path.parent.mkdir()
            path.write_text("{}")
            self.assertEqual(socdash.load_config(path)["project"], "my_chip")


def run_row(run, status, block="ddr_ctrl", inst="", ss="", test="t1", sig=""):
    return {"run_id": run, "date": socdash.dt.date(2026, 11, int(run[1:])), "block": block, "test": test,
            "seed": "1", "status": status, "duration_s": None, "signature": sig,
            "subsystem": ss, "instance": inst}


def tree_data(runs, subsystems=None):
    config = {"project": "P", "settings": dict(socdash.DEFAULT_SETTINGS),
              "block_subsystem": {b: ss for ss, bs in (subsystems or {}).items() for b in bs}}
    return {"config": config, "runs": runs}


class RegressionTreeTest(unittest.TestCase):
    def nodes(self, tree):
        return {n["id"]: n for n in tree["nodes"]}

    def test_rollup_counts_tests_at_every_level(self):
        runs = [
            run_row("r1", "PASS", inst="u_ddr0", ss="mem"), run_row("r2", "PASS", inst="u_ddr0", ss="mem"),
            run_row("r1", "PASS", inst="u_ddr1", ss="mem"), run_row("r2", "FAIL", inst="u_ddr1", ss="mem", sig="[X] bad"),
            run_row("r1", "FAIL", block="dma", inst="u_dma0", ss="mem"), run_row("r2", "PASS", block="dma", inst="u_dma0", ss="mem"),
        ]
        nodes = self.nodes(socdash.regression_tree(tree_data(runs)))
        mem, ddr, ddr1 = nodes["mem"], nodes["mem--ddr-ctrl"], nodes["mem--ddr-ctrl--u-ddr1"]
        self.assertEqual((mem["tests"], mem["tp"], mem["tf"]), (3, [2, 2], [1, 1]))
        self.assertEqual((ddr["tests"], ddr["tp"][-1], ddr["new_fail"], ddr["fixed"]), (2, 1, 1, 0))
        self.assertEqual((ddr1["new_fail"], ddr1["total"], ddr1["pass"]), (1, [1, 1], [1, 0]))
        self.assertEqual(nodes["mem--dma"]["fixed"], 1)
        self.assertEqual(nodes["all"]["children"], ["mem"])

    def test_one_failing_seed_fails_the_test_and_sims_still_count(self):
        runs = [run_row("r1", "PASS"), run_row("r1", "FAIL", sig="[X] e")]
        tree = socdash.regression_tree(tree_data(runs))
        top = self.nodes(tree)["all"]
        self.assertEqual((top["tp"], top["tf"], top["pass"], top["total"]), ([0], [1], [1], [2]))
        self.assertEqual(tree["tests"][0]["seeds"], "1/2")
        self.assertEqual(tree["tests"][0]["sig"], "[X] e")

    def test_config_subsystems_and_default_instance(self):
        runs = [run_row("r1", "PASS", block="uart"), run_row("r1", "PASS", block="gpio")]
        nodes = self.nodes(socdash.regression_tree(tree_data(runs, {"serial": ["uart"]})))
        self.assertIn("serial--uart--uart", nodes)  # instance defaults to the module name
        self.assertIn(socdash.node_slug((socdash.UNGROUPED, "gpio")), nodes)

    def test_not_run_since_and_never_passed(self):
        runs = [run_row("r1", "PASS", test="a"), run_row("r2", "FAIL", test="a"), run_row("r3", "FAIL", test="a"),
                run_row("r1", "PASS", test="gone"),
                run_row("r1", "FAIL", test="bad"), run_row("r2", "FAIL", test="bad"), run_row("r3", "FAIL", test="bad")]
        tree = socdash.regression_tree(tree_data(runs))
        tests = {t["test"]: t for t in tree["tests"]}
        self.assertEqual((tests["a"]["since"], tests["a"]["hist"]), ("r2", "PFF"))
        self.assertEqual((tests["gone"]["status"], tests["gone"]["hist"]), ("NOT RUN", "P--"))
        top = self.nodes(tree)["all"]
        self.assertEqual((top["not_run"], top["always_fail"]), (1, 1))

    def test_subsystem_listed_twice_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "config.json")
            path.write_text(json.dumps({"subsystems": {"a": ["x"], "b": ["x"]}}))
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load_config(path)
            self.assertIn("block 'x' is listed under both", str(ctx.exception))

    def test_build_writes_regression_page_beside_project_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "orion.html")
            self.assertEqual(socdash.main(["build", "--data", str(ORION), "--out", str(out)]), 0)
            reg = Path(tmp, "orion-regression.html").read_text()
            self.assertIn('"project":"orion.html"', reg)
            self.assertIn('"regression_href":"orion-regression.html"', out.read_text())


class OwnerTest(unittest.TestCase):
    def test_most_specific_scope_wins(self):
        owner = socdash.owner_lookup([{"owner": "A", "scope": "mem"}, {"owner": "B", "scope": "ddr/u1"},
                                      {"owner": "C", "scope": "ddr/u0/t9"}, {"owner": "D", "scope": "dma"}])
        self.assertEqual(owner("mem", "ddr", "u0", "t1"), "A")
        self.assertEqual(owner("mem", "ddr", "u1", "t1"), "B")
        self.assertEqual(owner("mem", "ddr", "u0", "t9"), "C")
        self.assertEqual(owner("mem", "dma", "u0", "t1"), "D")
        self.assertEqual(owner("io", "uart", "u0", "t1"), socdash.UNASSIGNED)

    def week_runs(self):
        # Week 1 ends 11-07 (runs on 11-06, 11-07), week 2 ends 11-14 (runs on 11-10, 11-14).
        rows = []
        for day, a, b in ((6, "PASS", "FAIL"), (7, "PASS", "FAIL"), (10, "FAIL", "PASS"), (14, "FAIL", "PASS")):
            rows.append(run_row(f"r{day}", a, block="ddr", inst="u0", ss="mem", test="ta"))
            rows.append(run_row(f"r{day}", b, block="ddr", inst="u1", ss="mem", test="tb"))
        rows.append(run_row("r14", "PASS", block="ddr", inst="u1", ss="mem", test="tnew"))
        for r in rows:
            r["date"] = socdash.dt.date(2026, 11, int(r["run_id"][1:]))
        return rows

    def test_weekly_progress_per_owner(self):
        data = tree_data(self.week_runs())
        data["config"]["settings"]["weeks"] = 3
        data["owners"] = [{"owner": "Asha", "scope": "mem"}, {"owner": "Elif", "scope": "ddr/u1"}]
        data["bugs"] = [{"block": "ddr", "opened": socdash.dt.date(2026, 11, 9), "closed": None, "owner": "Elif"},
                        {"block": "ddr", "opened": socdash.dt.date(2026, 11, 2), "closed": socdash.dt.date(2026, 11, 12),
                         "owner": ""}]
        tree = socdash.regression_tree(data)
        owners = tree["owners"]
        self.assertEqual([w["end"] for w in tree["weeks"]], ["2026-11-07", "2026-11-14"])  # empty week dropped
        self.assertEqual([w["s"] for w in tree["weeks"]], [None, 1])  # r7 is the last run before week 2
        by = {o["owner"]: o for o in owners["list"]}
        asha, elif_ = by["Asha"]["weeks"][1], by["Elif"]["weeks"][1]
        self.assertEqual((asha["tp_s"], asha["tp_e"], asha["new_fail"], asha["fixed"]), (1, 0, 1, 0))
        self.assertEqual((elif_["tp_s"], elif_["tp_e"], elif_["fixed"], elif_["added"]), (0, 2, 1, 1))
        self.assertEqual((elif_["sims"], elif_["sims_pass"]), (3, 3))
        self.assertEqual((elif_["bug_opened"], elif_["bug_unresolved"]), (1, 1))
        self.assertEqual((asha["bug_closed"], asha["bug_unresolved"]), (1, 0))

    def test_owner_file_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            (proj / "owners.csv").write_text("owner,scope\nAsha,ddr_ctl\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("owners.csv:2: scope 'ddr_ctl' matches no", str(ctx.exception))
            (proj / "owners.csv").write_text("owner,scope\nAsha,ddr_ctrl\nBen,ddr_ctrl\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("already owned by Asha", str(ctx.exception))

    def test_projects_without_owners_have_no_owner_view(self):
        tree = socdash.regression_tree(socdash.load(HERE / "projects" / "nova_io_hub"))
        self.assertIsNone(tree["owners"])
        self.assertEqual({t["o"] for t in tree["tests"]}, {""})


D = socdash.dt.date


class ProgressTest(unittest.TestCase):
    def dates(self, n):
        return [D(2026, 11, 1) + socdash.dt.timedelta(days=i) for i in range(n)]

    def test_forecast_statuses(self):
        days = self.dates(10)
        rising = [0.70 + 0.01 * i for i in range(10)]  # +7 points a week, 0.79 now
        f = socdash.forecast(days, rising, 0.90, D(2026, 11, 30), 10)
        self.assertEqual(f["status"], "on_track")
        self.assertEqual(f["eta"], "2026-11-21")  # 11 more points at 1 point a day
        self.assertEqual(socdash.forecast(days, rising, 0.90, D(2026, 11, 15), 10)["status"], "at_risk")
        self.assertEqual(socdash.forecast(days, rising, 0.90, None, 10)["status"], "projected")
        self.assertEqual(socdash.forecast(days, [0.8] * 10, 0.9, None, 10)["status"], "stalled")
        self.assertEqual(socdash.forecast(days, [0.5] * 7 + [0.95, 0.96, 0.97], 0.95, None, 10)["status"], "met")
        # One good run on its own is not "met": the last three must average at the bar.
        self.assertNotEqual(socdash.forecast(days, [0.8] * 9 + [0.99], 0.95, None, 10)["status"], "met")
        self.assertEqual(socdash.forecast(days[:2], rising[:2], 0.9, None, 10)["status"], "unknown")
        self.assertEqual(socdash.forecast(days, [None] * 10, 0.9, None, 10)["status"], "unknown")

    def test_run_weeks_and_fail_age(self):
        days = [D(2026, 11, d) for d in (2, 6, 9, 13, 14)]
        weeks = socdash.run_weeks(days, D(2026, 11, 14), 3)
        self.assertEqual([(w["end"], w["s"], w["e"], w["runs"]) for w in weeks],
                         [("2026-11-07", None, 1, 2), ("2026-11-14", 1, 4, 3)])  # the empty week is dropped
        status = {0: "PASS", 1: "FAIL", 3: "FAIL", 4: "TIMEOUT"}  # run 2 skipped
        self.assertEqual(socdash.fail_age(status, 4, days), 8)  # failing since Nov 6
        self.assertIsNone(socdash.fail_age(status, 0, days))

    def test_coverage_trend_carries_blocks_forward(self):
        hist = [{"date": D(2026, 11, 1), "block": "a", "metric": "line", "covered": 50, "total": 100, "target": 90},
                {"date": D(2026, 11, 1), "block": "b", "metric": "line", "covered": 80, "total": 100, "target": 90},
                {"date": D(2026, 11, 8), "block": "a", "metric": "line", "covered": 70, "total": 100, "target": 90}]
        tr = socdash.coverage_trend(hist)
        self.assertEqual([round(p["metrics"]["line"]["pct"]) for p in tr], [65, 75])  # b's Nov 1 value still counts
        self.assertIsNone(socdash.coverage_trend(hist[:2]))

    def test_testplan_trend(self):
        items = [{"id": "t1", "status": "passing"}, {"id": "t2", "status": "written"}, {"id": "t3", "status": "planned"}]
        hist = [{"date": D(2026, 11, 2), "id": "t1", "status": "written"},
                {"date": D(2026, 11, 9), "id": "t1", "status": "passing"},
                {"date": D(2026, 11, 9), "id": "t2", "status": "written"}]
        tr = socdash.testplan_trend(items, hist, D(2026, 11, 14), 3)
        self.assertEqual([(p["planned"], p["written"], p["passing"]) for p in tr], [(3, 0, 0), (2, 1, 0), (1, 1, 1)])
        self.assertIsNone(socdash.testplan_trend(items, [], D(2026, 11, 14), 3))

    def test_fix_speed(self):
        bugs = [{"severity": "S1", "status": "closed", "opened": D(2026, 11, 1), "closed": D(2026, 11, 5)},
                {"severity": "S1", "status": "closed", "opened": D(2026, 11, 1), "closed": D(2026, 11, 11)},
                {"severity": "S1", "status": "open", "opened": D(2026, 11, 2), "closed": None}]
        s1 = socdash.fix_speed(bugs, D(2026, 11, 14))[0]
        self.assertEqual((s1["closed"], s1["median"], s1["open"], s1["oldest_open"]), (2, 10, 1, 12))

    def test_owner_targets_and_coverage_reach_owner_weeks(self):
        tree = socdash.regression_tree(socdash.load(ORION))
        asha = next(o for o in tree["owners"]["list"] if o["owner"] == "Asha")
        last = asha["weeks"][-1]
        self.assertIsNotNone(last["target"])
        self.assertIsNotNone(last["cov_e"])
        self.assertIn(asha["forecast"]["status"], ("met", "on_track", "at_risk", "stalled", "projected", "unknown"))

    def test_optional_file_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            (proj / "owner_targets.csv").write_text("owner,week_end,target_passing\nZed,2026-11-21,4\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("owner 'Zed' is not in owners.csv", str(ctx.exception))
            (proj / "owner_targets.csv").unlink()
            (proj / "testplan_history.csv").write_text("date,id,status\n2026-11-01,TP-999,written\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("id 'TP-999' is not in the testplan", str(ctx.exception))

    def test_undated_coverage_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            (proj / "coverage.csv").write_text("block,metric,covered,total,target_pct\nddr_ctrl,line,90,100,98\n")
            payload = socdash.build_payload(socdash.load(proj))
            self.assertIsNone(payload["scopes"]["all"]["coverage_trend"])
            self.assertEqual(payload["scopes"]["all"]["coverage"]["cells"], 1)

    def test_overview_lists_owners_across_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "site")
            socdash.build_all(HERE / "projects", out, "P")
            html = (out / "index.html").read_text()
            self.assertIn('"owners":[{"owner":', html)
            self.assertIn('"forecast":{"status":', html)


class GatesAndTeamTest(unittest.TestCase):
    def gate_data(self, **extra):
        cfg = {"project": "P", "settings": dict(socdash.DEFAULT_SETTINGS), "block_subsystem": {},
               "gates": socdash.DEFAULT_GATES}
        runs = [run_row("r1", "FAIL", block="b"), run_row("r2", "PASS", block="b")]
        cov = [{"date": D(2026, 11, 1), "block": "b", "metric": m, "covered": 85, "total": 100, "target": 90}
               for m in socdash.CODE_METRICS + ("functional",)]
        cov += [{"date": D(2026, 11, 8), "block": "b", "metric": m, "covered": 96, "total": 100, "target": 90}
                for m in socdash.CODE_METRICS + ("functional",)]
        data = {"config": cfg, "runs": runs, "coverage": cov[-5:], "coverage_history": cov,
                "bugs": [{"id": "X-1", "block": "b", "severity": "S1", "status": "open", "opened": D(2026, 11, 1), "closed": None}],
                "testplan": [{"id": "t1", "block": "b", "status": "passing"}, {"id": "t2", "block": "b", "status": "written"}],
                "testplan_history": [], "gates": {}}
        data.update(extra)
        return data

    def cells(self, data, as_of=D(2026, 11, 14)):
        g = socdash.gate_matrix(data, as_of)
        return {gate["id"]: cell for gate, cell in zip(g["gates"], g["rows"][0]["cells"])}, g

    def test_auto_gates_follow_the_data(self):
        c, g = self.cells(self.gate_data())
        self.assertEqual((c["first_pass"]["s"], c["first_pass"]["d"]), ("done", "2026-11-02"))
        self.assertEqual((c["code_cov"]["s"], c["code_cov"]["d"]), ("done", "2026-11-08"))  # first week all >= 90
        self.assertEqual((c["func_cov"]["s"], c["func_cov"]["d"]), ("done", "2026-11-08"))
        self.assertEqual(c["features_tested"]["s"], "in_progress")
        self.assertIn("1/2", c["features_tested"]["note"])
        self.assertEqual(c["no_critical"]["s"], "in_progress")
        self.assertEqual((c["tb_bringup"]["s"], c["signoff"]["s"]), ("not_started", "not_started"))
        self.assertEqual(g["total"], 7)

    def test_due_dates_make_gates_at_risk_and_manual_status_counts(self):
        gates = {("b", "no_critical"): {"status": None, "date": D(2026, 11, 18), "note": ""},
                 ("b", "features_tested"): {"status": None, "date": D(2026, 12, 30), "note": ""},
                 ("b", "tb_bringup"): {"status": "done", "date": D(2026, 9, 1), "note": ""},
                 ("b", "first_pass"): {"status": None, "date": D(2026, 11, 10), "note": ""}}
        c, g = self.cells(self.gate_data(gates=gates))
        self.assertEqual((c["no_critical"]["s"], c["no_critical"]["d"], c["no_critical"]["due"]), ("at_risk", "2026-11-18", True))
        self.assertEqual(c["features_tested"]["s"], "in_progress")  # due later than the 7-day window
        self.assertEqual((c["tb_bringup"]["s"], c["tb_bringup"]["d"]), ("done", "2026-09-01"))
        # a gate the data says is passed ignores its (past) due date
        self.assertEqual((c["first_pass"]["s"], c["first_pass"]["d"]), ("done", "2026-11-02"))
        self.assertEqual(g["summary"]["at_risk"], 1)

    def test_workload_flags_only_clear_overload(self):
        cfg = {"project": "P", "settings": dict(socdash.DEFAULT_SETTINGS), "block_subsystem": {}}
        owners = [{"owner": n, "scope": b} for n, b in (("Ann", "a"), ("Bo", "b"), ("Cy", "c"))]
        plan = [{"id": f"x{i}", "block": "a", "status": "planned"} for i in range(14)] + \
               [{"id": "y", "block": "b", "status": "written"}, {"id": "z", "block": "c", "status": "passing"}]
        runs = [run_row("r1", "PASS", block=b) for b in "abc"]
        data = {"config": cfg, "owners": owners, "testplan": plan, "bugs": [], "runs": runs}
        w = socdash.workload(data)
        by = {p["owner"]: p for p in w["people"]}
        self.assertEqual([p["owner"] for p in w["people"]], ["Ann", "Bo", "Cy"])  # by name, never ranked
        self.assertEqual((by["Ann"]["total"], by["Ann"]["over"], by["Bo"]["over"]), (14, True, False))
        self.assertIsNone(socdash.workload({**data, "owners": []}))

    def test_triage_and_worklog(self):
        T = socdash.dt.datetime
        rows = [{"id": "1", "block": "b", "signature": "s", "failed_at": T(2026, 11, 10, 0), "triaged_at": T(2026, 11, 10, 10)},
                {"id": "2", "block": "b", "signature": "s", "failed_at": T(2026, 11, 11, 0), "triaged_at": T(2026, 11, 11, 20)},
                {"id": "3", "block": "c", "signature": "s", "failed_at": T(2026, 11, 13, 23, 59), "triaged_at": None}]
        t = socdash.triage_stats(rows, D(2026, 11, 14), 2)
        self.assertEqual(t["weeks"][-1], {"date": "2026-11-14", "median": 15.0, "count": 2})
        self.assertEqual((t["waiting"][0]["id"], t["waiting"][0]["age_h"]), ("3", 24.0))
        self.assertIsNone(socdash.triage_stats([], D(2026, 11, 14), 2))
        log = [{"week_end": D(2026, 11, 14), "owner": "a", "kind": "planned", "hours": 30, "label": "cov"},
               {"week_end": D(2026, 11, 14), "owner": "a", "kind": "unplanned", "hours": 10, "label": "fire"}]
        w = socdash.worklog_stats(log, 6)
        self.assertEqual((w["weeks"][0]["planned"], w["weeks"][0]["unplanned"], w["people"]), (30, 10, 1))

    def test_input_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            (proj / "gates.csv").write_text("block,gate,status,date\nddr_ctrl,tapeout,done,2026-11-01\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("gate 'tapeout' is not one of", str(ctx.exception))
            (proj / "gates.csv").unlink()
            (proj / "triage.csv").write_text("id,block,failed_at,triaged_at\n1,b,2026-11-02 10:00,2026-11-01 09:00\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("triaged_at is before failed_at", str(ctx.exception))
            path = Path(tmp, "config.json")
            path.write_text(json.dumps({"gates": [{"id": "a", "name": "A", "auto": "magic"}]}))
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load_config(path)
            self.assertIn("unknown auto 'magic'", str(ctx.exception))


class ScorecardTest(unittest.TestCase):
    def test_scorecards_compare_people_with_themselves(self):
        cards = socdash.build_payload(socdash.load(ORION))["team"]["scorecards"]
        self.assertEqual([c["owner"] for c in cards], sorted(c["owner"] for c in cards))  # name order
        asha = next(c for c in cards if c["owner"] == "Asha")
        self.assertNotIn("pcie_ctrl", asha["blocks"])  # owning one test there does not make the block hers
        self.assertEqual(len(asha["spark"]), 8)
        self.assertIsNotNone(asha["prior"])
        for c in cards:
            self.assertTrue(c["readiness"] is None or 0 <= c["readiness"] <= 1)

    def test_readiness_is_average_gate_completion_of_owned_blocks(self):
        cfg = {"project": "P", "settings": dict(socdash.DEFAULT_SETTINGS), "block_subsystem": {}}
        gates = {"rows": [{"block": "a", "done": 7, "cells": [0] * 7}, {"block": "b", "done": 0, "cells": [0] * 7}]}
        data = {"config": cfg, "owners": [{"owner": "Ann", "scope": "a"}, {"owner": "Ann", "scope": "b"}],
                "runs": [], "activity": [{"week_end": D(2026, 11, 14), "owner": "Ann", "tests_added": 3,
                                          "assertions_added": 2, "bugs_found": 1, "fails_debugged": 4, "mrs_merged": 1}]}
        card = socdash.scorecards(data, gates, None, D(2026, 11, 14))[0]
        self.assertEqual((card["readiness"], card["recent"]["tests_added"], card["spark"][-1]), (0.5, 3, 5))
        self.assertIsNone(card["prior"])

    def test_activity_owner_must_be_known(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            (proj / "engineer_activity.csv").write_text("week_end,owner,tests_added\n2026-11-21,Zed,3\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.load(proj)
            self.assertIn("owner 'Zed' is not in owners.csv", str(ctx.exception))


class MemberPageTest(unittest.TestCase):
    def test_each_person_gets_their_own_weekly_progress(self):
        m = socdash.build_member_payload(socdash.load(ORION), {})
        names = [p["name"] for p in m["people"]]
        self.assertEqual(names, sorted(names, key=str.lower))
        asha = next(p for p in m["people"] if p["name"] == "Asha")
        self.assertEqual(asha["role"], "DV lead, memory subsystem")
        self.assertIn({"name": "UVM", "level": 3}, asha["skills"])
        last = asha["weeks"][-1]
        for key in ("tp", "ran", "target", "plan_open", "bugs_open", "failing", "fixed", "new_fail"):
            self.assertIn(key, last)
        self.assertEqual(len(asha["activity"]), 12)  # member_weeks
        self.assertTrue(all(b["status"] in ("open", "fixed") for b in asha["bugs"]))
        self.assertTrue(all(g["block"] in asha["blocks"] for g in asha["gates"]))

    def test_no_owners_means_no_team_page(self):
        self.assertIsNone(socdash.build_member_payload(socdash.load(HERE / "projects" / "nova_io_hub"), {}))

    def test_single_build_writes_team_page_and_links_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "orion.html")
            self.assertEqual(socdash.main(["build", "--data", str(ORION), "--out", str(out)]), 0)
            self.assertTrue(Path(tmp, "orion-team.html").exists())
            self.assertIn('"team_href":"orion-team.html"', out.read_text())
            self.assertIn('"team":"orion-team.html"', Path(tmp, "orion-regression.html").read_text())


class TrackingTest(unittest.TestCase):
    def payload(self):
        return socdash.build_member_payload(socdash.load(ORION), {})

    def person(self, name):
        return next(p for p in self.payload()["people"] if p["name"] == name)

    def test_goals_blockers_leave_pulse_and_filed_bugs(self):
        elif_ = self.person("Elif")
        self.assertTrue(any(g["overdue"] for g in elif_["goals"]))  # a due date before as-of, not done
        rtl = next(b for b in elif_["blockers"] if b["reason"] == "RTL fix")
        self.assertTrue(rtl["ongoing"])
        self.assertEqual(rtl["days"], 17)  # started 16 days before as-of, counted inclusively
        self.assertEqual(len(elif_["blocked_days"]), 12)
        self.assertEqual(elif_["blocked_days"][-1], 7)
        self.assertEqual(elif_["pulse"][-1]["confidence"], 2)
        self.assertEqual(elif_["filed"]["total"], sum(elif_["filed"]["by_severity"].values()))
        chen = self.person("Chen")
        self.assertTrue(any(l["upcoming"] for l in chen["leave"]))

    def test_activity_extras_are_summed_or_averaged(self):
        rows = [{"week_end": D(2026, 11, 14), "owner": "a", "tests_added": 1, "assertions_added": 0, "bugs_found": 0,
                 "fails_debugged": 0, "mrs_merged": 0, "coverage_gained": 1.5, "reviews_given": 2, "review_wait_hours": 10},
                {"week_end": D(2026, 11, 13), "owner": "a", "tests_added": 2, "assertions_added": 0, "bugs_found": 0,
                 "fails_debugged": 0, "mrs_merged": 0, "coverage_gained": 0.5, "reviews_given": 1, "review_wait_hours": 20}]
        wk = socdash._activity_week(rows, "2026-11-14")
        self.assertEqual((wk["tests_added"], wk["coverage_gained"], wk["reviews_given"], wk["review_wait_hours"]), (3, 2.0, 3, 15.0))

    def test_leave_counts_weekdays_only(self):
        # The week ending Sat Nov 21 runs Sun Nov 15 to Sat Nov 21; leave Sat Nov 14 to Fri Nov 20
        # overlaps it on Nov 15-20: six days, five of them weekdays.
        spans = [{"start": D(2026, 11, 14), "end": D(2026, 11, 20)}]
        self.assertEqual(socdash._overlap_days(spans, "2026-11-21", D(2026, 11, 21), weekdays=True), 5)
        self.assertEqual(socdash._overlap_days(spans, "2026-11-21", D(2026, 11, 21)), 6)

    def test_team_summary_roster_skills_and_pulse(self):
        team = self.payload()["team"]
        self.assertEqual([r["name"] for r in team["rows"]], sorted(r["name"] for r in team["rows"]))
        self.assertIn("UVM", team["skills"])
        self.assertNotIn("UVM", team["single_cover"])
        self.assertIn("coherency", team["single_cover"])
        self.assertTrue(all(w["responses"] >= 0 for w in team["pulse"]))

    def test_tracking_input_errors(self):
        cases = [("goals.csv", "owner,goal,progress\nAsha,x,140\n", "progress must be 0 to 100"),
                 ("pulse.csv", "week_end,owner,workload\n2026-11-21,Asha,9\n", "workload must be 1 to 5"),
                 ("blockers.csv", "owner,reason,start,end\nAsha,x,2026-11-10,2026-11-01\n", "end is before start"),
                 ("leave.csv", "owner,start,end\nZed,2026-11-10,2026-11-11\n", "'Zed' is not in owners.csv or members.csv"),
                 ("members.csv", "name,skills\nAsha,UVM:7\n", "skill level for 'UVM' must be 1, 2 or 3")]
        for name, text, message in cases:
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp, "p")
                shutil.copytree(ORION, proj)
                (proj / name).write_text(text)
                with self.assertRaises(socdash.InputError, msg=name) as ctx:
                    socdash.load(proj)
                self.assertIn(message, str(ctx.exception))


class SafetyTest(unittest.TestCase):
    """Static guarantees about the generated pages. checks/browser_safety_check.js proves the
    same things in a real browser, including that hostile names never run."""

    TEMPLATES = sorted((HERE / "templates").glob("*.html")) + [HERE / "templates" / "viz.js"]

    def test_no_external_scripts_or_network_calls(self):
        import re
        for path in self.TEMPLATES:
            text = path.read_text()
            self.assertIsNone(re.search(r"<script[^>]+src=", text), f"{path.name} loads an external script")
            for banned in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "eval(", "new Function", "document.write"):
                self.assertNotIn(banned, text, f"{path.name} uses {banned}")
            links = re.findall(r"https?://[^\s\"')]+", text)
            self.assertTrue(all("fonts.googleapis.com" in u or "w3.org/2000/svg" in u for u in links),
                            f"{path.name} links outside Google Fonts: {links}")

    def test_palette_builds_results_as_text(self):
        text = (HERE / "templates" / "viz.js").read_text()
        palette = text[text.index("var Quick = (function"):]
        for page in ("overview.html", "project.html", "regression.html"):
            self.assertIn("Quick.setup(", (HERE / "templates" / page).read_text(), page)
        self.assertNotIn("innerHTML", palette)
        self.assertIn("textContent", palette)

    def test_hostile_names_are_escaped_in_built_pages(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, str(HERE / "checks" / "make_hostile_project.py"), tmp],
                                 capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            site = Path(tmp, "site")
            for page in site.glob("*.html"):
                html = page.read_text()
                # Only the page's own two script blocks close; payloads inside data are escaped.
                self.assertEqual(html.count("</script>"), 2, page.name)
                self.assertNotIn('<img src=x onerror="window.__pwned=1">', html.split('<script type="application/json"')[0])


class CollectLayoutTest(unittest.TestCase):
    def test_layout_fills_subsystem_and_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp, "logs")
            (logs / "memory_ss" / "ddr_ctrl" / "u_ddr1").mkdir(parents=True)
            (logs / "memory_ss" / "ddr_ctrl" / "u_ddr1" / "a.log").write_text(FAIL_LOG)
            out = Path(tmp, "runs.csv")
            socdash.collect(logs, "n1", "2026-11-21", out, None, "*.log", "subsystem/block/instance")
            with out.open() as f:
                row = next(csv.DictReader(f))
            self.assertEqual((row["subsystem"], row["block"], row["instance"], row["status"]),
                             ("memory_ss", "ddr_ctrl", "u_ddr1", "FAIL"))

    def test_layout_needs_matching_header_and_valid_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp, "logs")
            (logs / "ss" / "blk").mkdir(parents=True)
            (logs / "ss" / "blk" / "a.log").write_text(PASS_LOG)
            out = Path(tmp, "runs.csv")
            out.write_text(",".join(socdash.REGRESSION_COLS) + "\n")
            with self.assertRaises(socdash.InputError) as ctx:
                socdash.collect(logs, "n1", "2026-11-21", out, None, "*.log", "subsystem/block")
            self.assertIn("lacks column(s) subsystem", str(ctx.exception))
            with self.assertRaises(socdash.InputError):
                socdash.collect(logs, "n1", "2026-11-21", out, None, "*.log", "subsystem/module")


def ci(cid, when, ips, tests="", owner="Asha", fixes=""):
    return {"id": cid, "owner": owner, "time": socdash.dt.datetime.strptime(when, "%Y-%m-%d %H:%M"), "ips": ips.split(";"),
            "title": cid, "link": "", "kind": "test", "tests": [t for t in tests.split(";") if t], "fixes": [f for f in fixes.split(";") if f]}


class CheckinTest(unittest.TestCase):
    """Check-ins land in a run, are compared with the run before, and are suspects for new failures."""
    def data(self, checkins):
        t1, t2 = "PPFPPP", "PPPPFF"  # t1 fails in r3 only; t2 starts failing in r5
        runs = [run_row(f"r{i + 1}", "PASS" if a == "P" else "FAIL", test=t) for t, h in (("t1", t1), ("t2", t2)) for i, a in enumerate(h)]
        d = tree_data(runs)
        d["checkins"] = checkins
        return d

    def setUp(self):
        self.cis = [
            ci("A", "2026-11-03 21:00", "ddr_ctrl", tests="t1"),        # after the 20:00 cut-off: lands in r4
            ci("C", "2026-11-04 10:00", "ddr_ctrl", tests="t2"),        # same run as A
            ci("D", "2026-11-05 08:00", "ddr_ctrl", tests="t2", owner="Ben"),
            ci("B", "2026-11-05 09:00", "ddr_ctrl"),                    # whole module, lands in r5
            ci("E", "2026-11-07 09:00", "ddr_ctrl"),                    # after the last run
        ]
        self.res = socdash.checkin_impact(self.data(self.cis))
        self.by = {c["id"]: c for c in self.res["impacts"]}

    def test_landing_and_cutoff(self):
        self.assertEqual([self.by[k]["run"] for k in "ACDBE"], ["r4", "r4", "r5", "r5", None])

    def test_named_test_fixed_and_held(self):
        a = self.by["A"]
        self.assertEqual(a["scope_tests"], 1)  # names t1, so only t1 counts
        self.assertEqual((a["before_pass"], a["after_pass"]), (0, 1))
        self.assertEqual(len(a["fixed"]), 1); self.assertTrue(a["fixed"][0].endswith("/t1"))
        self.assertEqual(a["held"], 1)
        self.assertEqual(a["others"], 1)  # C touched the same module in r4

    def test_module_checkin_sees_new_failure(self):
        b = self.by["B"]
        self.assertEqual((b["scope_tests"], b["before_pass"], b["after_pass"]), (2, 2, 1))
        self.assertTrue(b["broke"] and b["broke"][0].endswith("/t2"))
        self.assertEqual(b["flaky"], [])

    def test_suspects_ranked_by_how_directly_they_touched_the_test(self):
        key = next(k for k in self.res["suspects"] if k[3] == "t2")
        sus = self.res["suspects"][key][4]  # first failing run index
        ids = [self.cis[c]["id"] for c, _ in sus["c"]]
        self.assertEqual(ids, ["D", "B"])  # D named t2 (score 3); B only the module (1); C landed before it last passed
        self.assertFalse(sus["flaky"])

    def test_flipping_test_is_flaky_not_broken(self):
        runs = [run_row(f"r{i + 1}", "PASS" if a == "P" else "FAIL") for i, a in enumerate("PFPFPPF")]
        d = tree_data(runs)
        d["checkins"] = [ci("X", "2026-11-07 09:00", "ddr_ctrl")]
        x = socdash.checkin_impact(d)
        self.assertEqual((x["impacts"][0]["broke"], len(x["impacts"][0]["flaky"])), ([], 1))
        self.assertTrue(next(iter(x["suspects"].values()))[6]["flaky"])

    def test_person_summary(self):
        p = socdash.checkin_person(self.res["impacts"], "Asha", D(2026, 11, 7), 7)
        self.assertEqual((p["landed"], p["with_new_failures"], p["tests_fixed"], p["fixes_held"]), (3, 1, 1, 1))
        self.assertEqual([c["id"] for c in p["list"]], ["E", "B", "C", "A"])
        self.assertEqual(sum(d["n"] for d in p["days"]), 4)
        self.assertEqual(p["by_ip"], [("ddr_ctrl", 4)])

    def test_loader_rejects_bad_rows(self):
        head = "id,owner,time,ips,title,link,kind,tests,fixes\n"
        cases = [("!1,Asha,2026-11-20 10:00,ddr_ctrl,x,javascript:alert(1),test,,\n", "http:// or https://"),
                 ("!1,Asha,2026-11-20 10:00,no_such_ip,x,,test,,\n", "ip 'no_such_ip'"),
                 ("!1,Asha,2026-11-20 10:00,ddr_ctrl,x,,test,no_such_test,\n", "test 'no_such_test'"),
                 ("!1,Asha,2026-11-20 10:00,ddr_ctrl,x,,test,,BUG-NOPE\n", "BUG-NOPE"),
                 ("!1,Asha,2026-11-20 10:00,ddr_ctrl,x,,test,,\n!1,Asha,2026-11-20 11:00,ddr_ctrl,y,,test,,\n", "appears twice")]
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp, "p")
            shutil.copytree(ORION, proj)
            for body, msg in cases:
                (proj / "checkins.csv").write_text(head + body)
                with self.assertRaises(socdash.InputError) as ctx:
                    socdash.load(proj)
                self.assertIn(msg, str(ctx.exception))

    def test_sample_pages_carry_checkins(self):
        data = socdash.load(ORION)
        reg = socdash.build_regression_payload(data, {})
        self.assertTrue(reg["checkins"])
        self.assertTrue(any("sus" in t for t in reg["tests"]))
        for ip, node in reg["ip_nodes"].items():
            self.assertIn(node, {n["id"] for n in reg["nodes"]}, ip)


class LeadBriefTest(unittest.TestCase):
    """The lead's weekly brief: who needs attention, why, with evidence."""
    @classmethod
    def setUpClass(cls):
        cls.brief = socdash.build_member_payload(socdash.load(ORION), {})["brief"]
        cls.by = {p["name"]: p for p in cls.brief["people"]}

    def test_working_days_skip_weekends_and_leave(self):
        fri = D(2026, 11, 20)
        self.assertEqual(socdash._weekdays_between(D(2026, 11, 13), fri), 5)
        self.assertEqual(socdash._weekdays_between(D(2026, 11, 13), fri, [(D(2026, 11, 17), D(2026, 11, 18))]), 3)

    def test_people_are_ordered_by_need(self):
        levels = [p["level"] for p in self.brief["people"]]
        rank = {"high": 0, "watch": 1, "away": 2, "ok": 3}
        self.assertEqual(levels, sorted(levels, key=rank.get))

    def test_quiet_person_is_flagged(self):
        dana = self.by["Dana"]
        quiet = [r for r in dana["reasons"] if r["kind"] == "quiet"]
        self.assertEqual(len(quiet), 1)
        self.assertIn("No check-ins for", quiet[0]["text"])

    def test_failures_after_checkins_carry_evidence(self):
        broke = [r for r in self.by["Elif"]["reasons"] if r["kind"] == "broke"][0]
        self.assertEqual(broke["level"], "high")
        nodes = set(socdash.ip_nodes(socdash.load(ORION)).values())
        for ref in broke["refs"]:
            self.assertTrue(ref["ci"].startswith("!"))
            self.assertTrue(ref["href"].startswith("https://"))
            self.assertIn(ref["node"], nodes)

    def test_blocked_and_target_reasons(self):
        kinds = {r["kind"] for r in self.by["Elif"]["reasons"]}
        self.assertTrue({"blocked", "target", "broke"} <= kinds)

    def test_grid_and_story(self):
        g = self.brief["grid"]
        self.assertEqual(len(g["dates"]), 14)
        self.assertEqual(g["dates"][-1], self.brief["end"])
        self.assertTrue(all(len(r["cells"]) == 14 for r in g["rows"]))
        self.assertTrue(self.brief["story"][0].startswith("In the 7 days to "))
        self.assertTrue(any(s.startswith("Needs you now:") for s in self.brief["story"]))

    def test_without_checkins_the_brief_still_works(self):
        data = socdash.load(ORION)
        data["checkins"] = []
        b = socdash.build_member_payload(data, {})["brief"]
        self.assertIsNone(b["grid"])
        self.assertTrue(all(p["week"] is None for p in b["people"]))
        self.assertTrue(any(r["kind"] == "blocked" for p in b["people"] for r in p["reasons"]))


if __name__ == "__main__":
    unittest.main()
