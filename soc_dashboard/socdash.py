#!/usr/bin/env python3
"""SoC verification dashboard.

Each project lives in its own folder with a config.json and four CSV files.
`build` makes one project's dashboard; `build-all` makes a dashboard for every
project folder plus an overview page; `collect` turns UVM logs into CSV rows.

    python3 socdash.py build     --data projects/orion_soc --out dashboard.html
    python3 socdash.py build-all --projects projects --out site
    python3 socdash.py collect   --logs sim/logs --run-id nightly_42 --date 2026-11-21 \
                                 --out projects/orion_soc/regression_runs.csv

Only the Python standard library is used, so it runs on any CI machine.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import urllib.parse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"

# Input files a project folder holds. config.json may rename any of them under "files".
DEFAULT_FILES = {"regression": "regression_runs.csv", "coverage": "coverage.csv",
                 "bugs": "bugs.csv", "testplan": "testplan.csv", "owners": "owners.csv",
                 "testplan_history": "testplan_history.csv", "owner_targets": "owner_targets.csv",
                 "gates": "gates.csv", "triage": "triage.csv", "worklog": "worklog.csv",
                 "activity": "engineer_activity.csv", "members": "members.csv",
                 "goals": "goals.csv", "blockers": "blockers.csv", "leave": "leave.csv", "pulse": "pulse.csv",
                 "checkins": "checkins.csv"}
# A project without one of these files simply goes without the views that need it.
OPTIONAL_FILES = {"owners", "testplan_history", "owner_targets", "gates", "triage", "worklog", "activity", "members",
                  "goals", "blockers", "leave", "pulse", "checkins"}
CHECKIN_COLS = ("id", "owner", "time", "ips")
CHECKIN_KINDS = ("test", "tb", "rtl_fix", "env", "doc", "other")
GOAL_COLS = ("owner", "goal")
GOAL_STATES = ("on_track", "at_risk", "done", "dropped")
BLOCKER_COLS = ("owner", "reason", "start")
LEAVE_COLS = ("owner", "start", "end")
PULSE_COLS = ("week_end", "owner")
PULSE_QUESTIONS = ("workload", "blockers", "confidence")  # each 1-5; for blockers 5 means "badly blocked"
BUG_RESOLUTIONS = ("valid", "rejected", "duplicate")
MEMBER_COLS = ("name",)
ACTIVITY_COLS = ("week_end", "owner")
# Per-person weekly counts in engineer_activity.csv; any column may be left out.
ACTIVITY_METRICS = ("tests_added", "assertions_added", "bugs_found", "fails_debugged", "mrs_merged")
# Optional extra activity columns: coverage points gained (from test grading), reviews given,
# and the average hours their merge requests waited for review (averaged, not summed).
ACTIVITY_EXTRA = ("coverage_gained", "reviews_given", "review_wait_hours")
ACTIVITY_AVERAGED = {"review_wait_hours"}
GATE_COLS = ("block", "gate")
GATE_STATES = ("done", "in_progress", "at_risk", "not_started")
TRIAGE_COLS = ("id", "block", "failed_at", "triaged_at")
WORKLOG_COLS = ("week_end", "owner", "kind", "hours")
WORK_KINDS = ("planned", "unplanned")
# Gates every block passes on the way to sign-off. "auto" gates are worked out from the data
# already loaded; the others come from gates.csv. config.json may replace this list.
DEFAULT_GATES = [
    {"id": "tb_bringup", "name": "TB bring-up"},
    {"id": "first_pass", "name": "First test passes", "auto": "first_pass"},
    {"id": "features_tested", "name": "All features tested", "auto": "testplan_passing"},
    {"id": "code_cov", "name": "Code coverage ≥ 90%", "auto": "code_coverage", "threshold": 90},
    {"id": "func_cov", "name": "Functional coverage ≥ 95%", "auto": "functional_coverage", "threshold": 95},
    {"id": "no_critical", "name": "No open critical bugs", "auto": "no_open_critical"},
    {"id": "signoff", "name": "DV sign-off"},
]
GATE_AUTOS = ("first_pass", "testplan_passing", "code_coverage", "functional_coverage", "no_open_critical")
TESTPLAN_HISTORY_COLS = ("date", "id", "status")
OWNER_TARGET_COLS = ("owner", "week_end", "target_passing")
OWNER_COLS = ("owner", "scope")
UNASSIGNED = "(unassigned)"
# Tunable settings a project may override under "settings" in config.json.
DEFAULT_SETTINGS = {"intermittent_window": 7, "bug_trend_weeks": 10, "stale_after_days": 3,
                    "test_history_runs": 10, "weeks": 6, "forecast_runs": 10, "stuck_days": 7,
                    "gate_risk_days": 7, "overload_factor": 1.5, "scorecard_weeks": 4, "sparkline_weeks": 8,
                    "member_weeks": 12, "checkin_cutoff_hour": 20, "fix_hold_runs": 3,
                    "quiet_days": 3}
UNGROUPED = "(no subsystem)"

STATUSES = ("PASS", "FAIL", "TIMEOUT", "ERROR")
SEVERITIES = ("S1", "S2", "S3", "S4")
BUG_STATES = ("open", "fixed", "closed")  # fixed = fix in RTL, awaiting regression proof
UNRESOLVED = ("open", "fixed")
TESTPLAN_STATES = ("planned", "written", "passing")
METRICS = ("line", "branch", "toggle", "fsm", "assertion", "functional")

REGRESSION_COLS = ("run_id", "date", "block", "test", "seed", "status", "duration_s", "signature")
COVERAGE_COLS = ("block", "metric", "covered", "total", "target_pct")
BUG_COLS = ("id", "title", "block", "severity", "status", "opened", "closed")
TESTPLAN_COLS = ("id", "block", "feature", "item", "milestone", "status", "test")


class InputError(Exception):
    """Raised when an input file is missing or malformed."""


# --------------------------------------------------------------------------- loading

def _date(value: str, where: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise InputError(f"{where}: '{value}' is not a YYYY-MM-DD date") from None


def _num(value: str, where: str, kind=float):
    try:
        return kind(value)
    except ValueError:
        raise InputError(f"{where}: '{value}' is not a number") from None


def read_csv(path: Path, required: tuple[str, ...]) -> list[dict]:
    if not path.exists():
        raise InputError(f"{path}: file not found")
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise InputError(f"{path.name}: missing column(s): {', '.join(missing)}")
        rows = []
        for line, raw in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in raw.items() if k}
            row["_where"] = f"{path.name}:{line}"
            rows.append(row)
    return rows


def _choice(row: dict, col: str, allowed: tuple[str, ...], *, upper=False) -> str:
    value = row[col].upper() if upper else row[col].lower()
    if value not in allowed:
        raise InputError(f"{row['_where']}: {col} '{row[col]}' must be one of {', '.join(allowed)}")
    return value


def load(data_dir: Path) -> dict:
    data_dir = Path(data_dir)
    config_path = data_dir / "config.json"
    if not config_path.exists():
        raise InputError(f"{config_path}: file not found")
    config = load_config(config_path)
    files = {k: data_dir / v for k, v in config["files"].items()}

    runs = []
    for r in read_csv(files["regression"], REGRESSION_COLS):
        runs.append({
            "run_id": r["run_id"],
            "date": _date(r["date"], r["_where"]),
            "block": r["block"],
            "test": r["test"],
            "seed": r["seed"],
            "status": _choice(r, "status", STATUSES, upper=True),
            "duration_s": _num(r["duration_s"], r["_where"]) if r["duration_s"] else None,
            "signature": r["signature"],
            # Optional hierarchy: subsystem > block (module) > instance.
            "subsystem": r.get("subsystem", ""),
            "instance": r.get("instance", ""),
        })
    if not runs:
        raise InputError("regression_runs.csv: no rows")

    # coverage.csv may hold one snapshot, or several told apart by an optional date column.
    coverage_history = []
    for r in read_csv(files["coverage"], COVERAGE_COLS):
        covered = _num(r["covered"], r["_where"], int)
        total = _num(r["total"], r["_where"], int)
        if total <= 0 or covered > total:
            raise InputError(f"{r['_where']}: need 0 <= covered <= total and total > 0")
        coverage_history.append({
            "date": _date(r["date"], r["_where"]) if r.get("date") else None,
            "block": r["block"],
            "metric": _choice(r, "metric", METRICS),
            "covered": covered,
            "total": total,
            "target": _num(r["target_pct"], r["_where"]),
        })
    latest_cov = {}
    for c in coverage_history:
        key = (c["block"], c["metric"])
        if key not in latest_cov or (c["date"] or dt.date.min) >= (latest_cov[key]["date"] or dt.date.min):
            latest_cov[key] = c
    coverage = list(latest_cov.values())

    bugs = []
    for r in read_csv(files["bugs"], BUG_COLS):
        status = _choice(r, "status", BUG_STATES)
        closed = _date(r["closed"], r["_where"]) if r["closed"] else None
        if status == "closed" and closed is None:
            raise InputError(f"{r['_where']}: closed bug needs a closed date")
        bugs.append({
            "id": r["id"], "title": r["title"], "block": r["block"],
            "severity": _choice(r, "severity", SEVERITIES, upper=True),
            "status": status,
            "opened": _date(r["opened"], r["_where"]),
            "closed": closed,
            "owner": r.get("owner", ""),  # optional; otherwise the block's owner from owners.csv
            "reporter": r.get("reporter", ""),  # optional: who filed it
            "resolution": _choice(r, "resolution", BUG_RESOLUTIONS) if r.get("resolution") else "",
        })

    milestones = [m["name"] for m in config.get("milestones", [])]
    testplan = []
    for r in read_csv(files["testplan"], TESTPLAN_COLS):
        if milestones and r["milestone"] not in milestones:
            raise InputError(f"{r['_where']}: milestone '{r['milestone']}' is not in config.json")
        testplan.append({
            "id": r["id"], "block": r["block"], "feature": r["feature"], "item": r["item"],
            "milestone": r["milestone"], "status": _choice(r, "status", TESTPLAN_STATES),
            "test": r["test"],
        })

    owners = []
    if files["owners"].exists() or "owners" in config.get("_explicit_files", ()):
        seen = {}
        for r in read_csv(files["owners"], OWNER_COLS):
            scope = r["scope"].strip("/")
            if not r["owner"] or not scope:
                raise InputError(f"{r['_where']}: owner and scope are both required")
            if scope in seen and seen[scope][0] != r["owner"]:
                raise InputError(f"{r['_where']}: scope '{scope}' is already owned by {seen[scope][0]} "
                                 f"({seen[scope][1]})")
            seen[scope] = (r["owner"], r["_where"])
            owners.append({"owner": r["owner"], "scope": scope, "_where": r["_where"]})
        check_owner_scopes(owners, runs, config)

    def optional(key):
        return files[key].exists() or key in config.get("_explicit_files", ())

    testplan_history = []
    if optional("testplan_history"):
        ids = {t["id"] for t in testplan}
        for r in read_csv(files["testplan_history"], TESTPLAN_HISTORY_COLS):
            if r["id"] not in ids:
                raise InputError(f"{r['_where']}: id '{r['id']}' is not in the testplan")
            testplan_history.append({"date": _date(r["date"], r["_where"]), "id": r["id"],
                                     "status": _choice(r, "status", TESTPLAN_STATES)})

    owner_targets = {}
    if optional("owner_targets"):
        names = {o["owner"] for o in owners}
        for r in read_csv(files["owner_targets"], OWNER_TARGET_COLS):
            if r["owner"] not in names:
                raise InputError(f"{r['_where']}: owner '{r['owner']}' is not in owners.csv")
            week_end = _date(r["week_end"], r["_where"]).isoformat()
            owner_targets[(r["owner"], week_end)] = _num(r["target_passing"], r["_where"], int)

    gates = {}
    if optional("gates"):
        gate_ids = {g["id"] for g in config["gates"]}
        for r in read_csv(files["gates"], GATE_COLS):
            if r["gate"] not in gate_ids:
                raise InputError(f"{r['_where']}: gate '{r['gate']}' is not one of {', '.join(sorted(gate_ids))}")
            gates[(r["block"], r["gate"])] = {
                "status": _choice(r, "status", GATE_STATES) if r.get("status") else None,
                "date": _date(r["date"], r["_where"]) if r.get("date") else None,
                "note": r.get("note", ""),
            }

    triage = []
    if optional("triage"):
        for r in read_csv(files["triage"], TRIAGE_COLS):
            failed = _datetime(r["failed_at"], r["_where"])
            done = _datetime(r["triaged_at"], r["_where"]) if r["triaged_at"] else None
            if done and done < failed:
                raise InputError(f"{r['_where']}: triaged_at is before failed_at")
            triage.append({"id": r["id"], "block": r["block"], "failed_at": failed, "triaged_at": done,
                           "signature": r.get("signature", "")})

    worklog = []
    if optional("worklog"):
        for r in read_csv(files["worklog"], WORKLOG_COLS):
            worklog.append({"week_end": _date(r["week_end"], r["_where"]), "owner": r["owner"],
                            "kind": _choice(r, "kind", WORK_KINDS), "hours": _num(r["hours"], r["_where"]),
                            "label": r.get("label", "") or ("planned work" if r["kind"].lower() == "planned" else "unplanned work")})

    activity = []
    if optional("activity"):
        names = {o["owner"] for o in owners}
        for r in read_csv(files["activity"], ACTIVITY_COLS):
            if names and r["owner"] not in names:
                raise InputError(f"{r['_where']}: owner '{r['owner']}' is not in owners.csv")
            row = {"week_end": _date(r["week_end"], r["_where"]), "owner": r["owner"]}
            for m in ACTIVITY_METRICS:
                row[m] = _num(r[m], r["_where"], int) if r.get(m) else 0
            for m in ACTIVITY_EXTRA:
                row[m] = _num(r[m], r["_where"]) if r.get(m) else None
            activity.append(row)

    members = []
    if optional("members"):
        for r in read_csv(files["members"], MEMBER_COLS):
            if not r["name"]:
                raise InputError(f"{r['_where']}: name is required")
            skills = []
            for x in r.get("skills", "").split(";"):  # "UVM:3; formal:2" or just "UVM; formal"
                if not x.strip():
                    continue
                name, _, level = x.strip().partition(":")
                lvl = _num(level.strip(), r["_where"], int) if level.strip() else None
                if lvl is not None and not 1 <= lvl <= 3:
                    raise InputError(f"{r['_where']}: skill level for '{name.strip()}' must be 1, 2 or 3")
                skills.append({"name": name.strip(), "level": lvl})
            members.append({"name": r["name"], "role": r.get("role", ""), "skills": skills,
                            "capacity": _num(r["capacity_hours"], r["_where"]) if r.get("capacity_hours") else None})

    known = {o["owner"] for o in owners} | {m["name"] for m in members}

    def person(r):
        if known and r["owner"] not in known:
            raise InputError(f"{r['_where']}: '{r['owner']}' is not in owners.csv or members.csv")
        return r["owner"]

    goals = []
    if optional("goals"):
        for r in read_csv(files["goals"], GOAL_COLS):
            progress = _num(r["progress"], r["_where"]) if r.get("progress") else 0
            if not 0 <= progress <= 100:
                raise InputError(f"{r['_where']}: progress must be 0 to 100")
            goals.append({"owner": person(r), "goal": r["goal"], "progress": progress,
                          "due": _date(r["due"], r["_where"]) if r.get("due") else None,
                          "status": _choice(r, "status", GOAL_STATES) if r.get("status") else ("done" if progress >= 100 else "on_track"),
                          "note": r.get("note", "")})

    blockers = []
    if optional("blockers"):
        for r in read_csv(files["blockers"], BLOCKER_COLS):
            start = _date(r["start"], r["_where"])
            end = _date(r["end"], r["_where"]) if r.get("end") else None
            if end and end < start:
                raise InputError(f"{r['_where']}: end is before start")
            blockers.append({"owner": person(r), "reason": r["reason"], "start": start, "end": end, "note": r.get("note", "")})

    leave = []
    if optional("leave"):
        for r in read_csv(files["leave"], LEAVE_COLS):
            start, end = _date(r["start"], r["_where"]), _date(r["end"], r["_where"])
            if end < start:
                raise InputError(f"{r['_where']}: end is before start")
            leave.append({"owner": person(r), "start": start, "end": end, "note": r.get("note", "")})

    checkins = []
    if optional("checkins"):
        cfg_ss = config["block_subsystem"]
        scopes_known, tests_known = set(), set()
        for r in runs:
            scopes_known.update((r["block"], f"{r['block']}/{r['instance'] or r['block']}"))
            tests_known.add(r["test"])
        bug_ids = {b["id"] for b in bugs}
        seen_ids = set()
        for r in read_csv(files["checkins"], CHECKIN_COLS):
            if r["id"] in seen_ids:
                raise InputError(f"{r['_where']}: check-in id '{r['id']}' appears twice")
            seen_ids.add(r["id"])
            ips = [x.strip().strip("/") for x in r["ips"].split(";") if x.strip()]
            if not ips:
                raise InputError(f"{r['_where']}: ips must name at least one block or block/instance")
            for ip in ips:
                if ip not in scopes_known:
                    raise InputError(f"{r['_where']}: ip '{ip}' is not a block or block/instance in the regression results")
            tests = [x.strip() for x in r.get("tests", "").split(";") if x.strip()]
            for t in tests:
                if t not in tests_known:
                    raise InputError(f"{r['_where']}: test '{t}' is not in the regression results")
            fixes = [x.strip() for x in r.get("fixes", "").split(";") if x.strip()]
            for f in fixes:
                if f not in bug_ids:
                    raise InputError(f"{r['_where']}: fixes '{f}', which is not in bugs.csv")
            link = r.get("link", "")
            if link and urllib.parse.urlsplit(link).scheme.lower() not in ("http", "https"):
                raise InputError(f"{r['_where']}: link must be an http:// or https:// address")
            checkins.append({"id": r["id"], "owner": person(r), "time": _datetime(r["time"], r["_where"]), "ips": ips,
                             "title": r.get("title", "") or r["id"], "link": link,
                             "kind": _choice(r, "kind", CHECKIN_KINDS) if r.get("kind") else "other",
                             "tests": tests, "fixes": fixes})
        checkins.sort(key=lambda c: c["time"])

    pulse = []
    if optional("pulse"):
        for r in read_csv(files["pulse"], PULSE_COLS):
            row = {"week_end": _date(r["week_end"], r["_where"]), "owner": person(r)}
            for q in PULSE_QUESTIONS:
                v = _num(r[q], r["_where"], int) if r.get(q) else None
                if v is not None and not 1 <= v <= 5:
                    raise InputError(f"{r['_where']}: {q} must be 1 to 5")
                row[q] = v
            pulse.append(row)

    return {"config": config, "dir": data_dir, "runs": runs, "coverage": coverage, "members": members,
            "goals": goals, "blockers": blockers, "leave": leave, "pulse": pulse, "checkins": checkins,
            "coverage_history": coverage_history, "bugs": bugs, "testplan": testplan,
            "testplan_history": testplan_history, "owners": owners, "owner_targets": owner_targets,
            "gates": gates, "triage": triage, "worklog": worklog, "activity": activity}


def _datetime(value: str, where: str) -> dt.datetime:
    """A date or a date and time: 2026-11-21, 2026-11-21 14:30 or 2026-11-21T14:30."""
    try:
        return dt.datetime.fromisoformat(value.replace(" ", "T", 1))
    except ValueError:
        raise InputError(f"{where}: '{value}' is not a date or date-time like 2026-11-21 14:30") from None


def check_owner_scopes(owners, runs, config):
    """Every owners.csv scope must name something in the regression results."""
    known = set()
    for r in runs:
        ss, mod, inst = hierarchy_path(r, config["block_subsystem"])
        known.update((ss, mod, f"{mod}/{inst}", f"{mod}/{inst}/{r['test']}"))
    for o in owners:
        if o["scope"] not in known:
            raise InputError(f"{o['_where']}: scope '{o['scope']}' matches no subsystem, module, "
                             f"module/instance or module/instance/test in the regression results")


def owner_lookup(owners):
    """Return owner(ss, module, instance, test): the most specific matching scope wins."""
    rules = {o["scope"]: o["owner"] for o in owners}

    def owner(ss, mod, inst=None, test=None):
        for scope in (f"{mod}/{inst}/{test}" if inst and test else None,
                      f"{mod}/{inst}" if inst else None, mod, ss):
            if scope and scope in rules:
                return rules[scope]
        return UNASSIGNED
    return owner


def load_config(path: Path) -> dict:
    """Read a project's config.json, check it, and fill in defaults."""
    try:
        config = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise InputError(f"{path}: invalid JSON at line {e.lineno}: {e.msg}") from None
    if not isinstance(config, dict):
        raise InputError(f"{path}: must be a JSON object")
    config["_explicit_files"] = sorted(config.get("files", {}))
    unknown_files = set(config.get("files", {})) - set(DEFAULT_FILES)
    if unknown_files:
        raise InputError(f"{path}: unknown key(s) in \"files\": {', '.join(sorted(unknown_files))}; "
                         f"use {', '.join(DEFAULT_FILES)}")
    unknown_settings = set(config.get("settings", {})) - set(DEFAULT_SETTINGS)
    if unknown_settings:
        raise InputError(f"{path}: unknown key(s) in \"settings\": {', '.join(sorted(unknown_settings))}; "
                         f"use {', '.join(DEFAULT_SETTINGS)}")
    names = [m.get("name") for m in config.get("milestones", [])]
    if any(not n for n in names) or len(set(names)) != len(names):
        raise InputError(f"{path}: every milestone needs a unique \"name\"")
    if config.get("current_milestone") and config["current_milestone"] not in names:
        raise InputError(f"{path}: current_milestone '{config['current_milestone']}' is not in milestones")
    subsystems = config.get("subsystems", {})
    if not isinstance(subsystems, dict) or not all(isinstance(v, list) for v in subsystems.values()):
        raise InputError(f"{path}: \"subsystems\" must map a subsystem name to a list of blocks")
    owner = {}
    for ss, blocks in subsystems.items():
        for b in blocks:
            if b in owner:
                raise InputError(f"{path}: block '{b}' is listed under both '{owner[b]}' and '{ss}'")
            owner[b] = ss
    config["block_subsystem"] = owner
    gates = config.get("gates", DEFAULT_GATES)
    if not isinstance(gates, list) or not gates:
        raise InputError(f"{path}: \"gates\" must be a non-empty list")
    seen_gates = set()
    for g in gates:
        if not isinstance(g, dict) or not g.get("id") or not g.get("name") or g["id"] in seen_gates:
            raise InputError(f"{path}: every gate needs a unique \"id\" and a \"name\"")
        if g.get("auto") and g["auto"] not in GATE_AUTOS:
            raise InputError(f"{path}: gate '{g['id']}' has unknown auto '{g['auto']}'; use {', '.join(GATE_AUTOS)}")
        seen_gates.add(g["id"])
    config["gates"] = gates
    config["project"] = config.get("project") or path.parent.name
    config["files"] = {**DEFAULT_FILES, **config.get("files", {})}
    config["settings"] = {**DEFAULT_SETTINGS, **config.get("settings", {})}
    return config


def discover_projects(root: Path) -> list[Path]:
    """Project folders under `root`: every immediate subfolder that holds a config.json."""
    root = Path(root)
    if not root.is_dir():
        raise InputError(f"{root}: folder not found")
    found = sorted(d for d in root.iterdir() if d.is_dir() and (d / "config.json").exists())
    if not found:
        raise InputError(f"{root}: no project folders with a config.json")
    return found


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


# --------------------------------------------------------------------------- analysis

def run_order(runs: list[dict]) -> list[tuple[str, dt.date]]:
    """Distinct (run_id, date) pairs, oldest first."""
    seen = {}
    for r in runs:
        seen.setdefault(r["run_id"], r["date"])
    return sorted(seen.items(), key=lambda kv: (kv[1], kv[0]))


def regression_trend(runs, order):
    by_run = defaultdict(Counter)
    for r in runs:
        by_run[r["run_id"]][r["status"]] += 1
    trend = []
    for run_id, date in order:
        c = by_run.get(run_id, Counter())
        total = sum(c.values())
        trend.append({
            "run": run_id, "date": date.isoformat(), "total": total,
            **{s.lower(): c[s] for s in STATUSES},
            "rate": (c["PASS"] / total) if total else None,
        })
    return trend


def failure_signatures(runs, order, limit=10):
    if not order:
        return []
    latest = order[-1][0]
    index = {run_id: i for i, (run_id, _) in enumerate(order)}
    first_seen, runs_seen = {}, defaultdict(set)
    for r in runs:
        if r["status"] == "PASS":
            continue
        sig = r["signature"] or "(no signature)"
        i = index[r["run_id"]]
        if sig not in first_seen or i < index[first_seen[sig]]:
            first_seen[sig] = r["run_id"]
        runs_seen[sig].add(r["run_id"])
    groups = {}
    for r in runs:
        if r["run_id"] != latest or r["status"] == "PASS":
            continue
        sig = r["signature"] or "(no signature)"
        g = groups.setdefault(sig, {"signature": sig, "count": 0, "tests": set(), "blocks": set(),
                                    "statuses": Counter()})
        g["count"] += 1
        g["tests"].add(r["test"])
        g["blocks"].add(r["block"])
        g["statuses"][r["status"]] += 1
    out = []
    for g in sorted(groups.values(), key=lambda g: (-g["count"], g["signature"])):
        out.append({
            "signature": g["signature"], "count": g["count"],
            "tests": sorted(g["tests"]), "blocks": sorted(g["blocks"]),
            "status": g["statuses"].most_common(1)[0][0],
            "first_seen": first_seen[g["signature"]],
            "runs_seen": len(runs_seen[g["signature"]]),
        })
    return out[:limit]


def intermittent_tests(runs, order, window=7, limit=10):
    """Tests that both passed and failed within the last `window` runs."""
    recent = [run_id for run_id, _ in order[-window:]]
    outcome = defaultdict(dict)  # (block, test) -> run -> PASS/FAIL
    for r in runs:
        if r["run_id"] not in recent:
            continue
        key = (r["block"], r["test"])
        # A run counts as failed for the test if any of its seeds failed.
        if outcome[key].get(r["run_id"], "PASS") == "PASS":
            outcome[key][r["run_id"]] = r["status"]
    out = []
    for (block, test), per_run in outcome.items():
        history = [per_run.get(run_id, "") for run_id in recent]
        ran = [h for h in history if h]
        fails = sum(1 for h in ran if h != "PASS")
        if 0 < fails < len(ran):
            out.append({"block": block, "test": test, "history": history,
                        "fails": fails, "ran": len(ran)})
    out.sort(key=lambda t: (-t["fails"], t["block"], t["test"]))
    return out[:limit]


def block_table(runs, order):
    if not order:
        return []
    latest = order[-1][0]
    prev = order[-2][0] if len(order) > 1 else None
    stats = defaultdict(lambda: {"latest": Counter(), "prev": Counter()})
    for r in runs:
        if r["run_id"] == latest:
            stats[r["block"]]["latest"][r["status"]] += 1
        elif r["run_id"] == prev:
            stats[r["block"]]["prev"][r["status"]] += 1
    rows = []
    for block, s in sorted(stats.items()):
        lt, pt = sum(s["latest"].values()), sum(s["prev"].values())
        rows.append({
            "block": block, "sims": lt,
            "rate": s["latest"]["PASS"] / lt if lt else None,
            "prev_rate": s["prev"]["PASS"] / pt if pt else None,
            "fail": s["latest"]["FAIL"] + s["latest"]["ERROR"],
            "timeout": s["latest"]["TIMEOUT"],
        })
    return rows


def coverage_summary(cells, scale=1.0):
    by_metric = {}
    for m in METRICS:
        mc = [c for c in cells if c["metric"] == m]
        if not mc:
            continue
        covered, total = sum(c["covered"] for c in mc), sum(c["total"] for c in mc)
        target = sum(c["target"] * c["total"] for c in mc) / total
        by_metric[m] = {"pct": 100 * covered / total, "target": target}
    met = sum(1 for c in cells if 100 * c["covered"] / c["total"] >= c["target"] * scale)
    return {"metrics": by_metric, "cells_met": met, "cells": len(cells)}


def bug_trend(bugs, as_of: dt.date, weeks=10):
    points = []
    for w in range(weeks - 1, -1, -1):
        end = as_of - dt.timedelta(days=7 * w)
        start = end - dt.timedelta(days=7)
        unresolved = sum(1 for b in bugs if b["opened"] <= end and (b["closed"] is None or b["closed"] > end))
        points.append({
            "date": end.isoformat(),
            "unresolved": unresolved,
            "found": sum(1 for b in bugs if start < b["opened"] <= end),
            "closed": sum(1 for b in bugs if b["closed"] and start < b["closed"] <= end),
        })
    return points


def testplan_rollup(items):
    features = {}
    for it in items:
        f = features.setdefault((it["block"], it["feature"]),
                                {"block": it["block"], "feature": it["feature"],
                                 **{s: 0 for s in TESTPLAN_STATES}})
        f[it["status"]] += 1
    totals = Counter(it["status"] for it in items)
    return {"features": list(features.values()),
            "totals": {s: totals[s] for s in TESTPLAN_STATES}, "items": len(items)}


def signoff(config, latest_rate, cells, bugs, testplan):
    """Evaluate every milestone's criteria. Returns a list of milestones."""
    names = [m["name"] for m in config.get("milestones", [])]
    out = []
    for i, m in enumerate(config.get("milestones", [])):
        crit = m.get("criteria", {})
        checks = []
        if "min_pass_rate" in crit:
            need = crit["min_pass_rate"]
            checks.append({"label": "Latest regression pass rate",
                           "need": f"≥ {need:.0%}",
                           "actual": "no runs" if latest_rate is None else f"{latest_rate:.1%}",
                           "ok": latest_rate is not None and latest_rate >= need})
        if "coverage_target_scale" in crit:
            scale = crit["coverage_target_scale"]
            short = [c for c in cells if 100 * c["covered"] / c["total"] < c["target"] * scale]
            checks.append({"label": "Coverage at target in every block and metric" if scale >= 1
                           else f"Coverage at {scale:.0%} of target in every block and metric",
                           "need": f"{len(cells)} of {len(cells)}",
                           "actual": f"{len(cells) - len(short)} of {len(cells)}",
                           "ok": not short,
                           "detail": [f"{c['block']} {c['metric']}" for c in short][:6]})
        for sev, limit in sorted(crit.get("max_unresolved_bugs", {}).items()):
            n = sum(1 for b in bugs if b["severity"] == sev and b["status"] in UNRESOLVED)
            checks.append({"label": f"Unresolved {sev} bugs", "need": f"≤ {limit}",
                           "actual": str(n), "ok": n <= limit})
        scope = [t for t in testplan if t["milestone"] in names[: i + 1]]
        for key, states, label in (("min_testplan_written", ("written", "passing"), "written"),
                                   ("min_testplan_passing", ("passing",), "passing")):
            if key in crit:
                need = crit[key]
                frac = (sum(1 for t in scope if t["status"] in states) / len(scope)) if scope else 1.0
                checks.append({"label": f"Testplan items up to {m['name']} {label}",
                               "need": f"≥ {need:.0%}", "actual": f"{frac:.0%} of {len(scope)}",
                               "ok": frac >= need})
        out.append({"name": m["name"], "date": m.get("date", ""), "checks": checks,
                    "met": all(c["ok"] for c in checks)})
    return out


def summarize(data: dict, block: str | None) -> dict:
    """Everything the page shows for one scope: the whole SoC (None) or a block."""
    pick = (lambda rows: rows) if block is None else (lambda rows: [r for r in rows if r["block"] == block])
    runs, cells, bugs, plan = (pick(data[k]) for k in ("runs", "coverage", "bugs", "testplan"))
    order = run_order(data["runs"])  # keep every run on the axis, even ones a block skipped
    settings = data["config"]["settings"]
    trend = regression_trend(runs, order)
    latest_rate = trend[-1]["rate"] if trend else None
    current = data["config"].get("current_milestone")
    milestones = signoff(data["config"], latest_rate, cells, bugs, plan)
    scale = next((m.get("criteria", {}).get("coverage_target_scale", 1.0)
                  for m in data["config"].get("milestones", []) if m["name"] == current), 1.0)
    return {
        "trend": trend,
        "signatures": failure_signatures(runs, order),
        "intermittent": intermittent_tests(runs, order, window=settings["intermittent_window"]),
        "blocks": block_table(runs, order) if block is None else [],
        "coverage": coverage_summary(cells, scale),
        "bugs": {
            "unresolved": {s: sum(1 for b in bugs if b["severity"] == s and b["status"] in UNRESOLVED)
                           for s in SEVERITIES},
            "awaiting_verify": sum(1 for b in bugs if b["status"] == "fixed"),
            "trend": bug_trend(bugs, data["as_of"], weeks=settings["bug_trend_weeks"]),
        },
        "testplan": testplan_rollup(plan),
        "signoff": milestones,
        "forecast": forecast([d for _, d in order], [t["rate"] for t in trend], current_milestone(data["config"])["need"],
                             current_milestone(data["config"])["due"], settings["forecast_runs"]),
        "coverage_trend": coverage_trend(pick(data["coverage_history"])),
        "testplan_trend": testplan_trend(plan, data["testplan_history"], data["as_of"], settings["bug_trend_weeks"]),
        "fix_speed": fix_speed(bugs, data["as_of"]),
    }


def coverage_trend(history):
    """Percent covered per metric at each coverage snapshot date (None if fewer than two)."""
    dated = sorted({c["date"] for c in history if c["date"]})
    if len(dated) < 2:
        return None
    points = []
    for day in dated:
        snap = {}
        for c in history:
            if c["date"] and c["date"] <= day:
                key = (c["block"], c["metric"])
                if key not in snap or c["date"] >= snap[key]["date"]:
                    snap[key] = c
        metrics = {}
        for m in METRICS:
            cells = [c for (b, mm), c in snap.items() if mm == m]
            if cells:
                total = sum(c["total"] for c in cells)
                metrics[m] = {"pct": 100 * sum(c["covered"] for c in cells) / total,
                              "target": sum(c["target"] * c["total"] for c in cells) / total,
                              "met": sum(1 for c in cells if 100 * c["covered"] / c["total"] >= c["target"]),
                              "cells": len(cells)}
        points.append({"date": day.isoformat(), "metrics": metrics})
    return points


def testplan_trend(items, history, as_of, weeks):
    """Planned / written / passing counts at the end of each week (None without history).

    An item's status on a day is its latest change on or before that day. Before its first
    recorded change it counts as planned; an item with no recorded changes keeps its
    current status throughout.
    """
    if not history:
        return None
    ids = {t["id"] for t in items}
    changes = defaultdict(list)
    for h in sorted(history, key=lambda h: h["date"]):
        if h["id"] in ids:
            changes[h["id"]].append(h)
    points = []
    for w in range(weeks - 1, -1, -1):
        day = as_of - dt.timedelta(days=7 * w)
        counts = Counter()
        for t in items:
            past = [h for h in changes.get(t["id"], []) if h["date"] <= day]
            counts[past[-1]["status"] if past else "planned" if changes.get(t["id"]) else t["status"]] += 1
        points.append({"date": day.isoformat(), **{s: counts[s] for s in TESTPLAN_STATES}})
    return points


def fix_speed(bugs, as_of):
    """Days from opened to closed per severity, and the age of what is still open."""
    out = []
    for sev in SEVERITIES:
        closed = sorted((b["closed"] - b["opened"]).days for b in bugs if b["severity"] == sev and b["closed"])
        open_ages = [(as_of - b["opened"]).days for b in bugs if b["severity"] == sev and b["status"] in UNRESOLVED]
        out.append({"severity": sev, "closed": len(closed),
                    "median": closed[len(closed) // 2] if closed else None,
                    "p90": closed[min(len(closed) - 1, int(len(closed) * 0.9))] if closed else None,
                    "open": len(open_ages), "oldest_open": max(open_ages) if open_ages else None})
    return out


STATUS_CHAR = {"PASS": "P", "FAIL": "F", "TIMEOUT": "T", "ERROR": "E"}


def node_slug(path: tuple) -> str:
    """Hash-safe id for a hierarchy node: letters, digits and hyphens only."""
    return "--".join(re.sub(r"[^A-Za-z0-9]+", "-", p).strip("-") or "x" for p in path) or "all"


def hierarchy_path(row: dict, block_subsystem: dict) -> tuple[str, str, str]:
    """(subsystem, module, instance) for a regression row.

    The CSV's subsystem column wins, then config.json "subsystems", then a catch-all group.
    A row without an instance is treated as the module's only instance.
    """
    ss = row.get("subsystem") or block_subsystem.get(row["block"], UNGROUPED)
    return ss, row["block"], row.get("instance") or row["block"]


def regression_tree(data: dict) -> dict:
    """Roll regression results up a subsystem > module > instance > test hierarchy.

    A test's result in a run is PASS only if every seed passed; otherwise it takes the
    status of its first non-passing seed. Progress at every level is counted in tests.
    Each test carries its full run history so the page can show any run, compare two
    runs, and draw a heatmap without another build.
    """
    cfg = data["config"]
    settings = cfg["settings"]
    order = run_order(data["runs"])
    run_ids = [r for r, _ in order]
    dates = [d for _, d in order]
    idx = {r: i for i, r in enumerate(run_ids)}
    n, latest, prev = len(run_ids), len(run_ids) - 1, len(run_ids) - 2
    history = settings["test_history_runs"]
    milestone = current_milestone(cfg)
    need, due = milestone["need"], milestone["due"]

    tests = {}  # (ss, module, instance, test) -> per-run results
    for r in data["runs"]:
        key = (*hierarchy_path(r, cfg["block_subsystem"]), r["test"])
        t = tests.setdefault(key, {"status": {}, "seeds": defaultdict(lambda: [0, 0]), "sig": {}})
        i = idx[r["run_id"]]
        if t["status"].get(i, "PASS") == "PASS":
            t["status"][i] = r["status"]
        seeds = t["seeds"][i]
        seeds[0] += r["status"] == "PASS"
        seeds[1] += 1
        if r["status"] != "PASS" and i not in t["sig"]:
            t["sig"][i] = r["signature"] or "(no signature)"

    def new_node(path):
        return {"id": node_slug(path), "name": path[-1] if path else cfg["project"],
                "level": ("project", "subsystem", "module", "instance")[len(path)],
                "path": list(path), "children": [],
                "sims": [Counter() for _ in range(n)], "tp": [0] * n, "tf": [0] * n,
                "tests": 0, "not_run": 0, "new_fail": 0, "fixed": 0, "always_fail": 0}

    nodes = {(): new_node(())}
    test_rows = []
    has_owners = bool(data.get("owners"))
    owner_of = owner_lookup(data.get("owners", []))
    sig_list, sig_ids = [], {}

    def sig_id(text):
        if text not in sig_ids:
            sig_ids[text] = len(sig_list)
            sig_list.append(text)
        return sig_ids[text]

    for key in sorted(tests):
        ss, mod, inst, name = key
        t = tests[key]
        paths = [(), (ss,), (ss, mod), (ss, mod, inst)]
        for depth in range(1, 4):
            if paths[depth] not in nodes:
                nodes[paths[depth]] = new_node(paths[depth])
                nodes[paths[depth - 1]]["children"].append(paths[depth])
        st = t["status"]
        cur, before = st.get(latest), st.get(prev)
        since = None
        if cur is not None:
            i = latest
            while i - 1 >= 0 and st.get(i - 1) is not None and (st[i - 1] == "PASS") == (cur == "PASS"):
                i -= 1
            since = run_ids[i]
        for path in paths:
            node = nodes[path]
            node["tests"] += 1
            for i, s in st.items():
                node["tp" if s == "PASS" else "tf"][i] += 1
            if cur is None:
                node["not_run"] += 1
            elif cur != "PASS" and before == "PASS":
                node["new_fail"] += 1
            elif cur == "PASS" and before is not None and before != "PASS":
                node["fixed"] += 1
            if st and all(s != "PASS" for s in st.values()):
                node["always_fail"] += 1
        seeds = t["seeds"].get(latest)
        hist = "".join(STATUS_CHAR.get(st.get(i), "-") for i in range(n))
        test_rows.append({
            "n": node_slug(paths[3]), "ss": ss, "mod": mod, "inst": inst, "test": name,
            "hist": hist,  # one character per run: P pass, F fail, T timeout, E error, - not run
            "fs": [[i, sig_id(sig)] for i, sig in sorted(t["sig"].items())],  # first error per failing run
            "status": cur or "NOT RUN",
            "seeds": f"{seeds[0]}/{seeds[1]}" if seeds else "",
            "since": since,
            "fail_days": fail_age(st, latest, dates),
            "new": cur is not None and cur != "PASS" and before == "PASS",
            "fixed": cur == "PASS" and before is not None and before != "PASS",
            "sig": t["sig"].get(latest, ""),
            "o": owner_of(ss, mod, inst, name) if has_owners else "",
        })

    for r in data["runs"]:
        path = hierarchy_path(r, cfg["block_subsystem"])
        i = idx[r["run_id"]]
        for depth in range(4):
            nodes[path[:depth]]["sims"][i][r["status"]] += 1

    out = []
    for path, node in nodes.items():
        sims = node.pop("sims")
        node["total"] = [sum(c.values()) for c in sims]
        node["pass"] = [c["PASS"] for c in sims]
        node["fail"] = [c["FAIL"] for c in sims]
        node["timeout"] = [c["TIMEOUT"] for c in sims]
        node["error"] = [c["ERROR"] for c in sims]
        last = sims[latest]
        node["latest"] = {"fail": last["FAIL"], "timeout": last["TIMEOUT"], "error": last["ERROR"]}
        node["children"] = [node_slug(c) for c in sorted(node["children"])]
        node["owners"] = sorted({t["o"] for t in test_rows if t["o"] and
                                 [t["ss"], t["mod"], t["inst"]][:len(path)] == list(path)})
        rates = [p / t if t else None for p, t in zip(node["pass"], node["total"])]
        node["forecast"] = forecast(dates, rates, need, due, settings["forecast_runs"])
        node["burn"] = burn_slope(dates, node["tp"], node["total"], settings["forecast_runs"])
        out.append(node)
    out.sort(key=lambda nd: nd["path"])
    weeks = run_weeks(dates, project_as_of(cfg, dates), settings["weeks"])
    return {"runs": [{"run": r, "date": d.isoformat()} for r, d in order],
            "nodes": out, "tests": test_rows, "sigs": sig_list, "history": min(history, n),
            "weeks": [{k: v for k, v in w.items() if k != "in"} for w in weeks],
            "stuck_days": settings["stuck_days"],
            "owners": owner_weeks(data, tests, order, owner_of, weeks) if has_owners else None}


def current_milestone(cfg) -> dict:
    """The milestone the project is working toward: name, due date and pass-rate bar."""
    m = next((m for m in cfg.get("milestones", []) if m["name"] == cfg.get("current_milestone")), None) or {}
    return {"name": m.get("name"), "due": dt.date.fromisoformat(m["date"]) if m.get("date") else None,
            "need": m.get("criteria", {}).get("min_pass_rate")}


def project_as_of(cfg, dates) -> dt.date:
    return dt.date.fromisoformat(cfg["as_of"]) if cfg.get("as_of") else dates[-1]


def run_weeks(dates, as_of, count):
    """Weeks of runs, oldest first, each ending `as_of - 7k` days and covering the 7 days before.

    `s` is the last run before the week began (None for the first week of data), `e` the
    week's last run, `in` the indexes of the week's runs. Weeks without runs are left out.
    """
    weeks = []
    for w in range(count - 1, -1, -1):
        end = as_of - dt.timedelta(days=7 * w)
        start = end - dt.timedelta(days=7)
        in_week = [i for i, d in enumerate(dates) if start < d <= end]
        if not in_week:
            continue
        before = [i for i, d in enumerate(dates) if d <= start]
        weeks.append({"start": start.isoformat(), "end": end.isoformat(), "runs": len(in_week),
                      "s": before[-1] if before else None, "e": in_week[-1], "in": set(in_week)})
    return weeks


def fail_age(status: dict, at: int, dates) -> int | None:
    """Days a test has been failing as of run `at` (runs it skipped don't break the streak)."""
    if status.get(at) in (None, "PASS"):
        return None
    first = at
    for j in range(at - 1, -1, -1):
        s = status.get(j)
        if s is None:
            continue
        if s == "PASS":
            break
        first = j
    return (dates[at] - dates[first]).days


def fit_line(xs, ys):
    """Least-squares line: returns (intercept, slope) or None if it can't be fitted."""
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


def forecast(dates, rates, need, due, window):
    """When will the pass rate reach `need`? Fits a line to the last `window` runs that ran.

    status: met (last three runs average at or above the bar), on_track (projected before `due`),
    at_risk (projected after `due`, or `due` has passed), stalled (not improving),
    projected (no due date to compare with), unknown (too little data or no bar).
    """
    pts = [(d, r) for d, r in zip(dates, rates) if r is not None][-window:]
    if need is None or len(pts) < 3:
        return {"status": "unknown"}
    last_date, last = pts[-1]
    recent = sum(r for _, r in pts[-3:]) / 3
    if recent >= need:  # the last three runs average at or above the bar
        return {"status": "met", "eta": last_date.isoformat()}
    xs = [(d - pts[0][0]).days for d, _ in pts]
    fit = fit_line(xs, [r for _, r in pts])
    if fit is None:
        return {"status": "unknown"}
    a, b = fit
    per_week = b * 7
    if per_week < 0.002:  # under 0.2 points a week: call it stalled
        return {"status": "stalled", "per_week": per_week}
    now = a + b * xs[-1]
    eta = last_date + dt.timedelta(days=max(1, math.ceil((need - now) / b - 1e-9)))  # 1e-9: float noise
    if due is None:
        status = "projected"
    else:
        status = "on_track" if eta <= due and last_date <= due else "at_risk"
    return {"status": status, "eta": eta.isoformat(), "per_week": per_week,
            "due": due.isoformat() if due else None}


def burn_slope(dates, passing, totals, window):
    """Tests gained per day over the last `window` runs, for the burn-up projection."""
    pts = [(d, p) for d, p, t in zip(dates, passing, totals) if t][-window:]
    if len(pts) < 3:
        return None
    fit = fit_line([(d - pts[0][0]).days for d, _ in pts], [p for _, p in pts])
    return fit[1] if fit else None


def owner_weeks(data, tests, order, owner_of, weeks):
    """Week-by-week progress for every owner, plus a pass-rate forecast per owner.

    "Start" is the last run before the week began (or nothing in the first week of data);
    "end" is the week's last run.
    """
    cfg = data["config"]
    dates = [d for _, d in order]
    run_ids = [r for r, _ in order]
    milestone = current_milestone(cfg)
    stuck = cfg["settings"]["stuck_days"]

    def blank():
        return {k: 0 for k in ("tp_s", "tp_e", "ran_s", "ran_e", "fail_e", "added", "new_fail", "fixed",
                               "sims", "sims_pass", "bug_opened", "bug_closed", "bug_unresolved", "stuck")}
    stats = defaultdict(lambda: [blank() for _ in weeks])
    scopes = defaultdict(list)
    for o in data["owners"]:
        scopes[o["owner"]].append(o["scope"])
    current_tests = Counter()
    oldest = defaultdict(lambda: [None for _ in weeks])

    for (ss, mod, inst, name), t in tests.items():
        o = owner_of(ss, mod, inst, name)
        st = t["status"]
        current_tests[o] += 1
        first = min(st)
        for wi, wk in enumerate(weeks):
            s = st.get(wk["s"]) if wk["s"] is not None else None
            e = st.get(wk["e"])
            x = stats[o][wi]
            x["tp_s"] += s == "PASS"
            x["tp_e"] += e == "PASS"
            x["ran_s"] += s is not None
            x["ran_e"] += e is not None
            x["fail_e"] += e is not None and e != "PASS"
            x["added"] += first in wk["in"]
            x["new_fail"] += s == "PASS" and e is not None and e != "PASS"
            x["fixed"] += s is not None and s != "PASS" and e == "PASS"
            age = fail_age(st, wk["e"], dates)
            if age is not None:
                x["stuck"] += age >= stuck
                if oldest[o][wi] is None or age > oldest[o][wi]["days"]:
                    oldest[o][wi] = {"days": age, "test": name, "where": f"{mod}/{inst}"}

    idx = {r: i for i, r in enumerate(run_ids)}
    sims = defaultdict(lambda: ([0] * len(order), [0] * len(order)))
    for r in data["runs"]:
        ss, mod, inst = hierarchy_path(r, cfg["block_subsystem"])
        o = owner_of(ss, mod, inst, r["test"])
        i = idx[r["run_id"]]
        sims[o][0][i] += 1
        sims[o][1][i] += r["status"] == "PASS"
        for wi, wk in enumerate(weeks):
            if i in wk["in"]:
                stats[o][wi]["sims"] += 1
                stats[o][wi]["sims_pass"] += r["status"] == "PASS"

    block_ss = {}
    for r in data["runs"]:
        block_ss.setdefault(r["block"], hierarchy_path(r, cfg["block_subsystem"])[0])

    def block_owner(block):
        return owner_of(block_ss.get(block, cfg["block_subsystem"].get(block, UNGROUPED)), block)

    fix_days = defaultdict(list)  # owner -> [(closed date, days to fix)]
    for b in data["bugs"]:
        o = b.get("owner") or block_owner(b["block"])
        if b["closed"]:
            fix_days[o].append((b["closed"], (b["closed"] - b["opened"]).days))
        for wi, wk in enumerate(weeks):
            start, end = dt.date.fromisoformat(wk["start"]), dt.date.fromisoformat(wk["end"])
            x = stats[o][wi]
            x["bug_opened"] += start < b["opened"] <= end
            x["bug_closed"] += b["closed"] is not None and start < b["closed"] <= end
            x["bug_unresolved"] += b["opened"] <= end and (b["closed"] is None or b["closed"] > end)

    # Functional coverage of the blocks each owner owns at module level, at each week's end.
    cov = defaultdict(lambda: defaultdict(dict))  # owner -> date -> block -> (covered, total)
    for c in data.get("coverage_history", []):
        if c["metric"] == "functional" and c["date"]:
            cov[block_owner(c["block"])][c["date"]][c["block"]] = (c["covered"], c["total"])

    def coverage_at(o, day):
        snap = {}
        for d in sorted(cov[o]):
            if d <= day:
                snap.update(cov[o][d])
        if not snap:
            return None
        return 100 * sum(c for c, _ in snap.values()) / sum(t for _, t in snap.values())

    for o in list(stats):
        for wi, wk in enumerate(weeks):
            x = stats[o][wi]
            end = dt.date.fromisoformat(wk["end"])
            start = dt.date.fromisoformat(wk["start"])
            x["target"] = data.get("owner_targets", {}).get((o, wk["end"]))
            x["cov_s"] = coverage_at(o, start) if wk["s"] is not None else None
            x["cov_e"] = coverage_at(o, end)
            done = sorted(days for closed, days in fix_days[o] if closed <= end)
            x["fix_median"] = done[len(done) // 2] if done else None
            x["oldest"] = oldest[o][wi]

    names = sorted(stats, key=lambda o: (o == UNASSIGNED, o.lower()))
    return {
        "list": [{"owner": o, "scopes": sorted(scopes.get(o, [])), "tests": current_tests[o],
                  "weeks": stats[o],
                  "forecast": forecast(dates, [p / t if t else None for t, p in zip(*sims[o])],
                                       milestone["need"], milestone["due"], cfg["settings"]["forecast_runs"])}
                 for o in names],
    }


def _activity_week(rows, end_iso):
    end = dt.date.fromisoformat(end_iso)
    wk = [a for a in rows if end - dt.timedelta(days=7) < a["week_end"] <= end]
    out = {"end": end_iso}
    for m in ACTIVITY_METRICS:
        out[m] = sum(a[m] for a in wk)
    for m in ACTIVITY_EXTRA:
        vals = [a[m] for a in wk if a.get(m) is not None]
        out[m] = (round(sum(vals) / len(vals), 1) if m in ACTIVITY_AVERAGED else round(sum(vals), 1)) if vals else None
    return out


def _overlap_days(spans, end_iso, as_of, weekdays=False):
    """Days in the week ending `end_iso` covered by any span (an open span runs to as_of)."""
    end = dt.date.fromisoformat(end_iso)
    days = set()
    for sp in spans:
        a, b = sp["start"], sp["end"] or as_of
        for k in range(7):
            d = end - dt.timedelta(days=k)
            if a <= d <= b and (not weekdays or d.weekday() < 5):
                days.add(d)
    return len(days)


def _pulse_week(rows, end_iso):
    end = dt.date.fromisoformat(end_iso)
    wk = [q for q in rows if end - dt.timedelta(days=7) < q["week_end"] <= end]
    out = {"end": end_iso}
    for q in PULSE_QUESTIONS:
        vals = [r[q] for r in wk if r[q] is not None]
        out[q] = round(sum(vals) / len(vals), 2) if vals else None
    return out


def _bugs_filed(bugs):
    by_sev = Counter(b["severity"] for b in bugs)
    res = Counter(b["resolution"] or "valid" for b in bugs)
    return {"total": len(bugs), "by_severity": {s: by_sev[s] for s in SEVERITIES},
            "valid": res["valid"], "rejected": res["rejected"], "duplicate": res["duplicate"]}


def _team_summary(people, data, long_ends):
    """Whole-team view: a roster row per person, a skills matrix and the team's average pulse."""
    rows = []
    for p in people:
        last = p["weeks"][-1] if p["weeks"] else {}
        rows.append({
            "name": p["name"], "slug": p["slug"], "role": p["role"], "readiness": p["readiness"],
            "tp": last.get("tp"), "ran": last.get("ran"), "target": last.get("target"),
            "open": (last.get("plan_open", 0) + last.get("bugs_open", 0) + last.get("failing", 0)) if last else None,
            "goals_done": sum(g["status"] == "done" for g in p["goals"]), "goals": len(p["goals"]),
            "goals_overdue": sum(g["overdue"] for g in p["goals"]),
            "blocked_now": sum(b["ongoing"] for b in p["blockers"]),
            "on_leave": any(l["now"] for l in p["leave"]),
            "pulse": p["pulse"][-1] if p["pulse"] else None,
        })
    skills = []
    for p in people:
        for sk in p["skills"]:
            if sk["name"] not in skills:
                skills.append(sk["name"])
    matrix = [{"name": p["name"], "levels": {sk["name"]: (sk["level"] or 0) for sk in p["skills"]}} for p in people]
    cover = {s: sum(1 for m in matrix if s in m["levels"]) for s in skills}
    pulse = None
    if data.get("pulse"):
        pulse = [_pulse_week(data["pulse"], end) for end in long_ends]
        for wk, end in zip(pulse, long_ends):
            e = dt.date.fromisoformat(end)
            wk["responses"] = sum(1 for q in data["pulse"] if e - dt.timedelta(days=7) < q["week_end"] <= e)
    return {"rows": rows, "skills": skills, "matrix": matrix, "single_cover": [s for s in skills if cover[s] == 1],
            "pulse": pulse, "size": len(people)}


def _weekdays_between(after: dt.date, upto: dt.date, away=()):
    """Working days after `after` up to and including `upto`, not counting days inside `away` ranges."""
    n, d = 0, after + dt.timedelta(days=1)
    while d <= upto:
        if d.weekday() < 5 and not any(s <= d <= e for s, e in away):
            n += 1
        d += dt.timedelta(days=1)
    return n


def lead_brief(people: list, ci, tree: dict, data: dict, as_of: dt.date) -> dict:
    """What a verification lead needs this week: who needs them and why, with the evidence.

    For each person, over the 7 days to `as_of`: their check-ins (how many, which days, which
    IPs), what passed or broke after them, and whether those new failures are still failing.
    Then the reasons to step in, strongest first: blocked, failures after their check-ins that
    are still failing, behind their weekly target, gone quiet (no check-ins for `quiet_days`
    working days, leave excluded), long-failing tests, a worried pulse, overdue goals, and a
    forecast at risk. Each reason carries links to its evidence. Plain text only.

    "Still failing after their check-ins" uses the blamelist (see checkin_impact): tests failing
    now whose failure streak began this week, where this person's check-in landed between the
    last pass and the first failure and named the test or touched its instance.
    """
    cfg = data["config"]["settings"]
    impacts = ci["impacts"] if ci else None
    nodes_all = ip_nodes(data)
    order, status = test_status_by_run(data) if ci else ([], {})
    run_dates = [d for _, d in order]
    culprits = defaultdict(list)  # person -> [{test, checkin, link, node, flaky}]
    for t in tree["tests"] if ci else []:
        if t["status"] in ("PASS", "NOT RUN"):
            continue
        key = (t["ss"], t["mod"], t["inst"], t["test"])
        st, sus = status.get(key, {}), ci["suspects"].get(key, {})
        passes = [i for i, v in st.items() if v == "PASS"]
        first = min((i for i in st if i > max(passes, default=-1)), default=None)
        if first is None or first not in sus or run_dates[first] < as_of - dt.timedelta(days=6):
            continue
        for cidx, score in sus[first]["c"]:
            c = impacts[cidx]
            if score >= 2 and not any(x["test"] == f"{t['inst']}/{t['test']}" for x in culprits[c["owner"]]):
                culprits[c["owner"]].append({"test": f"{t['inst']}/{t['test']}", "checkin": c["id"], "link": c["link"],
                                             "node": nodes_all.get(f"{t['mod']}/{t['inst']}"), "flaky": sus[first]["flaky"]})
    start = as_of - dt.timedelta(days=6)
    prev_start = start - dt.timedelta(days=7)
    nodes = ip_nodes(data)
    out_people, grid_rows = [], []
    grid_dates = [(as_of - dt.timedelta(days=k)).isoformat() for k in range(13, -1, -1)]
    totals = Counter()
    team_ips = set()
    for p in people:
        name, reasons, wins = p["name"], [], []
        away = [(dt.date.fromisoformat(l["start"]), dt.date.fromisoformat(l["end"])) for l in p["leave"]]
        on_leave = any(l["now"] for l in p["leave"])
        week = None
        if impacts is not None:
            mine = [c for c in impacts if c["owner"] == name and c["date"] <= as_of.isoformat()]
            wk = [c for c in mine if c["date"] >= start.isoformat()]
            prev = [c for c in mine if prev_start.isoformat() <= c["date"] < start.isoformat()]
            landed = [c for c in wk if c["run_index"] is not None]
            still = culprits.get(name, [])
            firm = [x for x in still if not x["flaky"]]
            ips = Counter(ip for c in wk for ip in c["ips"])
            last = max((c["date"] for c in mine), default=None)
            week = {"checkins": len(wk), "prev": len(prev), "days": len({c["date"] for c in wk}),
                    "ips": ips.most_common(), "fixed": sum(len(c["fixed"]) for c in landed),
                    "held": sum(c["held"] or 0 for c in landed),
                    "broke": sum(len(c["broke"]) for c in landed), "still": len(still), "pending": len(wk) - len(landed),
                    "last": last}
            totals.update({"checkins": len(wk), "prev": len(prev), "fixed": week["fixed"], "broke": week["broke"], "still": len(still)})
            if wk:
                totals["active"] += 1
            team_ips.update(ips)
            per_day = Counter(c["date"] for c in mine)
            red_day = {c["date"] for c in mine if c.get("broke")}
            grid_rows.append({"name": name, "slug": p["slug"], "cells": [{"n": per_day[d], "red": d in red_day} for d in grid_dates],
                              "away": [any(s <= dt.date.fromisoformat(d) <= e for s, e in away) for d in grid_dates]})
            if still:
                refs = [{"label": x["test"], "ci": x["checkin"], "node": x["node"], "href": x["link"]} for x in still[:4]]
                reasons.append({"level": "high" if firm else "watch", "kind": "broke",
                                "text": f"{len(still)} test{'s' if len(still) != 1 else ''} started failing this week after their check-ins and still fail{'s' if len(still) == 1 else ''}"
                                        + ("" if firm else f" ({'they were' if len(still) != 1 else 'it was'} flipping before, so low confidence)"),
                                "refs": refs})
            quiet = _weekdays_between(dt.date.fromisoformat(last), as_of, away) if last else None
            if not on_leave and (last is None or quiet >= cfg["quiet_days"]):
                reasons.append({"level": "watch", "kind": "quiet",
                                "text": f"No check-ins for {quiet} working days (last on {last})" if last else "No check-ins yet",
                                "refs": []})
            if week["fixed"]:
                wins.append(f"{week['fixed']} test{'s' if week['fixed'] != 1 else ''} passing after their check-ins"
                            + (f", {week['held']} still passing {cfg['fix_hold_runs']} runs later" if week["held"] else ""))
        for b in p["blockers"]:
            if b["ongoing"]:
                reasons.append({"level": "high" if b["days"] >= 3 else "watch", "kind": "blocked",
                                "text": f"Blocked {b['days']} day{'s' if b['days'] != 1 else ''}: {b['reason']}" + (f" ({b['note']})" if b["note"] else ""),
                                "refs": []})
        w = p["weeks"]
        if w and w[-1]["target"] is not None and w[-1]["tp"] < w[-1]["target"]:
            short = w[-1]["target"] - w[-1]["tp"]
            again = len(w) > 1 and w[-2]["target"] is not None and w[-2]["tp"] < w[-2]["target"]
            reasons.append({"level": "high" if again else "watch", "kind": "target",
                            "text": f"{short} short of this week's target ({w[-1]['tp']} of {w[-1]['target']} passing)" + (", second week running" if again else ""),
                            "refs": []})
        elif w and w[-1]["target"] is not None:
            wins.append(f"Met this week's target ({w[-1]['tp']} of {w[-1]['target']})")
        if len(w) > 1 and w[-1]["tp"] > w[-2]["tp"]:
            up = w[-1]["tp"] - w[-2]["tp"]
            wins.append(f"+{up} test{'s' if up != 1 else ''} passing since last week")
        stuck = [f for f in p["failing"] if (f["days"] or 0) >= data["config"]["settings"]["stuck_days"]]
        if stuck:
            n_stuck = sum(1 for _ in stuck) if p["failing_total"] <= len(p["failing"]) else f"{len(stuck)}+"
            reasons.append({"level": "watch", "kind": "stuck",
                            "text": f"{n_stuck} test{'s' if len(stuck) != 1 else ''} failing {cfg['stuck_days']}+ days; longest {stuck[0]['test']} ({stuck[0]['days']} days)",
                            "refs": [{"label": f"{f['where']}/{f['test']}", "node": nodes.get(f["where"]) or nodes.get(f["where"].split("/")[0])} for f in stuck[:3]]})
        if p["pulse"]:
            q = p["pulse"][-1]
            if q["blockers"] is not None and q["blockers"] >= 4:
                reasons.append({"level": "watch", "kind": "pulse", "text": f"Says they are blocked ({q['blockers']:g} of 5) in this week's pulse", "refs": []})
            if q["confidence"] is not None and q["confidence"] <= 2:
                reasons.append({"level": "watch", "kind": "pulse", "text": f"Low confidence ({q['confidence']:g} of 5) in this week's pulse", "refs": []})
            if q["workload"] is not None and q["workload"] >= 5:
                reasons.append({"level": "watch", "kind": "pulse", "text": "Workload at 5 of 5 in this week's pulse", "refs": []})
        late = [g for g in p["goals"] if g["overdue"]]
        if late:
            reasons.append({"level": "watch", "kind": "goals", "text": f"{len(late)} goal{'s' if len(late) != 1 else ''} overdue: " + "; ".join(g["goal"] for g in late[:2]), "refs": []})
        fs = (p["forecast"] or {}).get("status")
        if fs in ("at_risk", "stalled"):
            reasons.append({"level": "watch", "kind": "forecast",
                            "text": "Pass rate is not improving" if fs == "stalled" else "Pass rate forecast misses the milestone date", "refs": []})
        heads = [f"On leave until {l['end']}" if l["now"] else f"Leave {l['start']} to {l['end']}" for l in p["leave"]
                 if l["now"] or (l["upcoming"] and dt.date.fromisoformat(l["start"]) <= as_of + dt.timedelta(days=14))]
        order = {"high": 0, "watch": 1}
        reasons.sort(key=lambda r: order[r["level"]])
        level = "away" if on_leave else reasons[0]["level"] if reasons else "ok"
        out_people.append({"name": name, "slug": p["slug"], "level": level, "reasons": reasons, "wins": wins,
                           "heads_up": heads, "week": week})
    rank = {"high": 0, "watch": 1, "away": 2, "ok": 3}
    out_people.sort(key=lambda x: (rank[x["level"]], -sum(r["level"] == "high" for r in x["reasons"]), -len(x["reasons"]), x["name"].lower()))

    def names(level):
        return [x for x in out_people if x["level"] == level]
    story = []
    if impacts is not None:
        d = totals["checkins"] - totals["prev"]
        story.append(f"In the 7 days to {as_of.isoformat()}, {totals['active']} of {len(people)} people made {totals['checkins']} check-ins "
                     f"across {len(team_ips)} IPs ({'+' if d >= 0 else '−'}{abs(d)} on the week before).")
        story.append(f"They were followed by {totals['fixed']} tests passing and {totals['broke']} new failures.")
        still_tests = {x["test"] for v in culprits.values() for x in v}
        if still_tests:
            story.append(f"{len(still_tests)} test{'s' if len(still_tests) != 1 else ''} that started failing this week {'are' if len(still_tests) != 1 else 'is'} still failing; "
                         "the check-ins that landed just before are listed under each person.")
    hi, watch = names("high"), names("watch")
    if hi:
        story.append("Needs you now: " + "; ".join(f"{x['name']} – {x['reasons'][0]['text'][:1].lower() + x['reasons'][0]['text'][1:]}" for x in hi) + ".")
    if watch:
        story.append("Keep an eye on " + ", ".join(x["name"] for x in watch) + ".")
    ok = names("ok")
    if ok:
        story.append(", ".join(x["name"] for x in ok) + (" is" if len(ok) == 1 else " are") + " on track.")
    away_now = names("away")
    if away_now:
        story.append(", ".join(x["name"] for x in away_now) + " on leave.")
    return {"start": start.isoformat(), "end": as_of.isoformat(), "story": story, "people": out_people,
            "grid": {"dates": grid_dates, "rows": grid_rows} if impacts is not None else None,
            "quiet_days": cfg["quiet_days"]}


def build_member_payload(data: dict, links: dict) -> dict | None:
    """Progress for each team member, week by week, for the team member page.

    Everything is per person and compared with that person's own earlier weeks: tests passing
    against their weekly target, open work at each week's end, their activity, how their time
    split, the gates of the blocks they own, and what is failing or open for them right now.
    """
    if not data.get("owners"):
        return None
    cfg = data["config"]
    order = run_order(data["runs"])
    dates = [d for _, d in order]
    as_of = project_as_of(cfg, dates)
    data = {**data, "as_of": as_of}
    tree = regression_tree(data)
    weeks = tree["weeks"]
    owner_of = owner_lookup(data["owners"])
    gates = gate_matrix(data, as_of)
    load = workload(data)
    cards = {c["owner"]: c for c in (scorecards(data, gates, load, as_of) or [])}
    owner_rows = {o["owner"]: o for o in tree["owners"]["list"]}
    block_ss = {}
    for r in data["runs"]:
        block_ss.setdefault(r["block"], hierarchy_path(r, cfg["block_subsystem"])[0])

    def block_owner(block):
        return owner_of(block_ss.get(block, cfg["block_subsystem"].get(block, UNGROUPED)), block)

    # testplan items still open at each week's end, per owner of the item's block
    changes = defaultdict(list)
    for h in sorted(data["testplan_history"], key=lambda h: h["date"]):
        changes[h["id"]].append(h)

    def status_on(item, day):
        past = [h for h in changes.get(item["id"], []) if h["date"] <= day]
        return past[-1]["status"] if past else ("planned" if changes.get(item["id"]) else item["status"])
    plan_open = defaultdict(lambda: [0] * len(weeks))
    for t in data["testplan"]:
        who = block_owner(t["block"])
        for wi, wk in enumerate(weeks):
            if status_on(t, dt.date.fromisoformat(wk["end"])) != "passing":
                plan_open[who][wi] += 1

    roster = {m["name"]: m for m in data.get("members", [])}
    span = cfg["settings"]["member_weeks"]
    ci = checkin_impact(data) if data.get("checkins") else None
    impacts = ci["impacts"] if ci else None
    long_ends = [(as_of - dt.timedelta(days=7 * w)).isoformat() for w in range(span - 1, -1, -1)]
    people = []
    for name in sorted({o["owner"] for o in data["owners"]}, key=str.lower):
        ow = owner_rows.get(name)
        if not ow:
            continue
        card = cards.get(name, {})
        acts = [a for a in data.get("activity", []) if a["owner"] == name]
        logs = [w for w in data.get("worklog", []) if w["owner"] == name]
        wk_rows = []
        for wi, wk in enumerate(weeks):
            start, end = dt.date.fromisoformat(wk["start"]), dt.date.fromisoformat(wk["end"])
            x = ow["weeks"][wi]
            act = {m: sum(a[m] for a in acts if start < a["week_end"] <= end) for m in ACTIVITY_METRICS}
            hours = Counter()
            for w in logs:
                if start < w["week_end"] <= end:
                    hours[w["kind"]] += w["hours"]
            wk_rows.append({
                "end": wk["end"], "tp": x["tp_e"], "ran": x["ran_e"], "target": x["target"],
                "fixed": x["fixed"], "new_fail": x["new_fail"], "added": x["added"],
                "plan_open": plan_open[name][wi], "bugs_open": x["bug_unresolved"], "failing": x["fail_e"],
                "sims": x["sims"], "sims_pass": x["sims_pass"], "cov": x["cov_e"],
                "activity": act if acts else None,
                "planned": hours["planned"] if logs else None, "unplanned": hours["unplanned"] if logs else None,
            })
        mine = [t for t in tree["tests"] if t["o"] == name]
        failing = sorted(({"test": t["test"], "where": f"{t['mod']}/{t['inst']}", "status": t["status"],
                           "days": t["fail_days"], "sig": t["sig"]}
                          for t in mine if t["status"] not in ("PASS", "NOT RUN")), key=lambda t: -(t["days"] or 0))
        bugs = sorted(({"id": b["id"], "title": b["title"], "severity": b["severity"], "status": b["status"],
                        "block": b["block"], "age": (as_of - b["opened"]).days}
                       for b in data["bugs"] if b["status"] in UNRESOLVED and (b.get("owner") or block_owner(b["block"])) == name),
                      key=lambda b: (b["severity"], -b["age"]))
        blocks = card.get("blocks", [])
        people.append({
            "name": name, "slug": slugify(name), "scopes": sorted(o["scope"] for o in data["owners"] if o["owner"] == name),
            "role": roster.get(name, {}).get("role", ""), "skills": roster.get(name, {}).get("skills", []),
            "capacity": roster.get(name, {}).get("capacity"),
            "blocks": blocks, "readiness": card.get("readiness"), "forecast": ow["forecast"],
            "tests_now": len([t for t in mine if t["status"] != "NOT RUN"]),
            "gates": [row for row in gates["rows"] if row["block"] in blocks],
            "weeks": wk_rows, "failing": failing[:12], "failing_total": len(failing), "bugs": bugs,
            "activity": [_activity_week(acts, end) for end in long_ends] if acts else None,
            "time": [{"end": d.isoformat(), "planned": sum(w["hours"] for w in logs if w["week_end"] == d and w["kind"] == "planned"),
                      "unplanned": sum(w["hours"] for w in logs if w["week_end"] == d and w["kind"] == "unplanned")}
                     for d in sorted({w["week_end"] for w in logs})[-span:]] if logs else None,
            "goals": [{**g, "due": g["due"].isoformat() if g["due"] else None,
                       "overdue": bool(g["due"] and g["due"] < as_of and g["status"] not in ("done", "dropped"))}
                      for g in data.get("goals", []) if g["owner"] == name],
            "blockers": sorted(({"reason": b["reason"], "note": b["note"], "start": b["start"].isoformat(),
                                 "end": b["end"].isoformat() if b["end"] else None, "ongoing": b["end"] is None or b["end"] > as_of,
                                 "days": ((min(b["end"], as_of) if b["end"] else as_of) - b["start"]).days + 1}
                                for b in data.get("blockers", []) if b["owner"] == name and b["start"] <= as_of),
                               key=lambda b: (not b["ongoing"], b["start"]), reverse=False),
            "blocked_days": [_overlap_days([b for b in data.get("blockers", []) if b["owner"] == name], end, as_of) for end in long_ends],
            "leave": [{"start": l["start"].isoformat(), "end": l["end"].isoformat(), "note": l["note"],
                       "now": l["start"] <= as_of <= l["end"], "upcoming": l["start"] > as_of}
                      for l in data.get("leave", []) if l["owner"] == name and l["end"] >= as_of - dt.timedelta(days=7 * span)],
            "leave_days": [_overlap_days([{**l, "end": l["end"]} for l in data.get("leave", []) if l["owner"] == name], end, as_of, weekdays=True) for end in long_ends],
            "pulse": [_pulse_week([q for q in data.get("pulse", []) if q["owner"] == name], end) for end in long_ends]
                     if any(q["owner"] == name for q in data.get("pulse", [])) else None,
            "filed": _bugs_filed([b for b in data["bugs"] if b.get("reporter") == name])
                     if any(b.get("reporter") for b in data["bugs"]) else None,
            "long_ends": long_ends,
            "checkins": checkin_person(impacts, name, as_of, 7 * span) if impacts is not None else None,
        })
    milestone = current_milestone(cfg)
    return {
        "project": cfg["project"], "as_of": as_of.isoformat(), "links": links,
        "milestone": milestone["name"], "due": milestone["due"].isoformat() if milestone["due"] else None,
        "need": milestone["need"], "gate_names": [g["name"] for g in gates["gates"]],
        "stuck_days": cfg["settings"]["stuck_days"], "people": people,
        "team": _team_summary(people, data, long_ends),
        "brief": lead_brief(people, ci, tree, data, as_of),
        "ip_nodes": ip_nodes(data),
        "cutoff_hour": cfg["settings"]["checkin_cutoff_hour"], "hold_runs": cfg["settings"]["fix_hold_runs"],
        "weeks_options": [w for w in (4, 8, 12) if w <= span] or [span],
        "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }


def test_status_by_run(data):
    """Run order, and each test's result per run index (worst seed): {(ss, mod, inst, test): {i: status}}."""
    order = run_order(data["runs"])
    idx = {r: i for i, (r, _) in enumerate(order)}
    out = defaultdict(dict)
    for r in data["runs"]:
        key = (*hierarchy_path(r, data["config"]["block_subsystem"]), r["test"])
        i = idx[r["run_id"]]
        if out[key].get(i, "PASS") == "PASS":
            out[key][i] = r["status"]
    return order, out


def _in_scope(checkin, key):
    """How directly a check-in covers a test: 3 named the test, 2 its instance, 1 its module, 0 not at all."""
    ss, mod, inst, test = key
    hit = 0
    for ip in checkin["ips"]:
        m, _, i = ip.partition("/")
        if m == mod and (not i or i == inst):
            hit = max(hit, 2 if i else 1)
    if hit and test in checkin["tests"]:
        hit = 3
    return hit


def checkin_impact(data: dict) -> dict:
    """Link every check-in to the nightly run that first included it and to its tests.

    A check-in made before `checkin_cutoff_hour` lands in that day's run, a later one in the
    next run. For the tests in its IPs (or only the tests it names), it compares the run before
    with the run it landed in: passing before and after, tests it appears to have fixed, and
    tests that started failing. A fix "held" if the test still passes `fix_hold_runs` runs later.
    Every new failure also gets ranked suspects: check-ins that landed since the test last
    passed (the blamelist), scored by how directly they touched it, with low confidence when
    the test has been flipping, since flaky tests mislead culprit finding.
    """
    cfg = data["config"]
    order, status = test_status_by_run(data)
    dates = [d for _, d in order]
    n = len(order)
    cutoff = cfg["settings"]["checkin_cutoff_hour"]
    hold = cfg["settings"]["fix_hold_runs"]
    landed = []
    for c in data.get("checkins", []):
        day = c["time"].date() + (dt.timedelta(days=1) if c["time"].hour >= cutoff else dt.timedelta(0))
        i = next((k for k, d in enumerate(dates) if d >= day), None)
        landed.append(i)
    by_run = defaultdict(list)
    for ci, i in enumerate(landed):
        if i is not None:
            by_run[i].append(ci)

    def flaky_before(st, i, window=10):
        """Did the test flip between pass and fail 3+ times in the runs before run i?"""
        seen = [st[k] for k in range(max(0, i - window), i) if st.get(k) is not None]
        return sum(1 for a, b in zip(seen, seen[1:]) if (a == "PASS") != (b == "PASS")) >= 3
    impacts = []
    for ci, c in enumerate(data.get("checkins", [])):
        i = landed[ci]
        keys = [k for k in status if _in_scope(c, k)]
        if c["tests"] and any(k[3] in c["tests"] for k in keys):
            keys = [k for k in keys if k[3] in c["tests"]]
        row = {"id": c["id"], "owner": c["owner"], "time": c["time"].isoformat(timespec="minutes"), "date": c["time"].date().isoformat(),
               "ips": c["ips"], "title": c["title"], "link": c["link"], "kind": c["kind"], "tests": c["tests"], "fixes": c["fixes"],
               "run": order[i][0] if i is not None else None, "run_index": i, "scope_tests": len(keys)}
        if i is not None:
            before = [status[k].get(i - 1) for k in keys] if i > 0 else []
            after = [status[k].get(i) for k in keys]
            later = min(n - 1, i + hold)
            fixed = [k for k in keys if i > 0 and status[k].get(i - 1) not in (None, "PASS") and status[k].get(i) == "PASS"]
            went_red = [k for k in keys if i > 0 and status[k].get(i - 1) == "PASS" and status[k].get(i) not in (None, "PASS")]
            broke = [k for k in went_red if not flaky_before(status[k], i)]
            flaky = [k for k in went_red if flaky_before(status[k], i)]
            row.update({
                "before_pass": sum(s == "PASS" for s in before), "before_ran": sum(s is not None for s in before),
                "after_pass": sum(s == "PASS" for s in after), "after_ran": sum(s is not None for s in after),
                "fixed": [f"{k[2]}/{k[3]}" for k in fixed], "broke": [f"{k[2]}/{k[3]}" for k in broke],
                "flaky": [f"{k[2]}/{k[3]}" for k in flaky],
                "held": sum(1 for k in fixed if status[k].get(later) == "PASS") if later > i else None,
                "others": sum(1 for cj in by_run[i] if cj != ci and any(_in_scope(data["checkins"][cj], k) for k in keys)),
            })
        impacts.append(row)

    # Suspects for each new failure: check-ins landed after the test's last passing run, up to
    # and including the run where it first failed.
    suspects = {}
    for key, st in status.items():
        flips = 0
        prev = None
        for i in range(n):
            s = st.get(i)
            if s is None:
                continue
            if prev is not None and (s == "PASS") != (prev == "PASS"):
                flips += 1
            if prev == "PASS" and s != "PASS":
                last_pass = max(k for k in range(i) if st.get(k) == "PASS")
                cands = []
                for j in range(last_pass + 1, i + 1):
                    for ci in by_run.get(j, []):
                        score = _in_scope(data["checkins"][ci], key)
                        if score:
                            cands.append([ci, score])
                if cands:
                    cands.sort(key=lambda x: -x[1])
                    suspects.setdefault(key, {})[i] = {"c": cands[:4], "flaky": flaky_before(st, i)}
            prev = s
    return {"impacts": impacts, "suspects": suspects}


def checkin_person(impacts: list, name: str, as_of: dt.date, days: int) -> dict:
    """One person's check-ins: the list (latest first), per-day counts, per-IP counts and stability."""
    mine = [c for c in impacts if c["owner"] == name]
    start = as_of - dt.timedelta(days=days - 1)
    per_day = Counter(c["date"] for c in mine)
    landed = [c for c in mine if c["run_index"] is not None]
    return {
        "list": list(reversed(mine)),
        "days": [{"date": (start + dt.timedelta(days=k)).isoformat(), "n": per_day[(start + dt.timedelta(days=k)).isoformat()]} for k in range(days)],
        "by_ip": Counter(ip for c in mine for ip in c["ips"]).most_common(),
        "landed": len(landed),
        "with_new_failures": sum(1 for c in landed if c.get("broke")),
        "tests_fixed": sum(len(c.get("fixed", [])) for c in landed),
        "fixes_held": sum(c.get("held") or 0 for c in landed),
    }


def build_regression_payload(data: dict, links: dict) -> dict:
    cfg = data["config"]
    milestone = current_milestone(cfg)
    order = run_order(data["runs"])
    return {
        "project": cfg["project"],
        "latest_run": order[-1][0],
        "as_of": project_as_of(cfg, [d for _, d in order]).isoformat(),
        "milestone": milestone["name"],
        "due": milestone["due"].isoformat() if milestone["due"] else None,
        "need": milestone["need"],
        "links": links,
        "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        **_with_checkins(regression_tree(data), data),
    }


def ip_nodes(data: dict) -> dict:
    """Regression-page node id for every block and block/instance, so IP names can link there."""
    out = {}
    for r in data["runs"]:
        ss, mod, inst = hierarchy_path(r, data["config"]["block_subsystem"])
        out[mod] = node_slug((ss, mod))
        out[f"{mod}/{inst}"] = node_slug((ss, mod, inst))
    return out


def _with_checkins(tree: dict, data: dict) -> dict:
    """Add check-ins to the regression tree: the list, and suspects on each newly failing test."""
    if not data.get("checkins"):
        tree["checkins"] = None
        return tree
    ci = checkin_impact(data)
    tree["checkins"] = ci["impacts"]
    tree["ip_nodes"] = ip_nodes(data)
    for t in tree["tests"]:
        sus = ci["suspects"].get((t["ss"], t["mod"], t["inst"], t["test"]))
        if sus:
            t["sus"] = {str(i): v for i, v in sus.items()}
    return tree


CODE_METRICS = ("line", "branch", "toggle", "fsm")


def _latest_cells(history, block, metrics, day=None):
    """Latest coverage cell per metric for a block, on or before `day` (all dates if None)."""
    snap = {}
    for c in history:
        if c["block"] != block or c["metric"] not in metrics:
            continue
        if day is not None and c["date"] is not None and c["date"] > day:
            continue
        if c["metric"] not in snap or (c["date"] or dt.date.min) >= (snap[c["metric"]]["date"] or dt.date.min):
            snap[c["metric"]] = c
    return snap


def _gate_auto(data, block, gate):
    """(met: True/False/None for no data, date passed or None, note) for an automatic gate."""
    kind = gate["auto"]
    if kind == "first_pass":
        runs = [r for r in data["runs"] if r["block"] == block]
        if not runs:
            return None, None, "no runs yet"
        passed = sorted(r["date"] for r in runs if r["status"] == "PASS")
        return (True, passed[0], f"first pass {passed[0]:%b %d}") if passed else (False, None, "no passing run yet")
    if kind == "testplan_passing":
        items = [t for t in data["testplan"] if t["block"] == block]
        if not items:
            return None, None, "no testplan items"
        passing = sum(1 for t in items if t["status"] == "passing")
        note = f"{passing}/{len(items)} items passing"
        if passing < len(items):
            return False, None, note
        ids = {t["id"] for t in items}
        dates = [h["date"] for h in data["testplan_history"] if h["id"] in ids and h["status"] == "passing"]
        return True, max(dates) if dates else None, note
    if kind in ("code_coverage", "functional_coverage"):
        metrics = CODE_METRICS if kind == "code_coverage" else ("functional",)
        threshold = gate.get("threshold", 90 if kind == "code_coverage" else 95)
        hist = data["coverage_history"]
        snap = _latest_cells(hist, block, metrics)
        if not snap:
            return None, None, "no coverage data"
        pcts = {m: 100 * c["covered"] / c["total"] for m, c in snap.items()}
        low = min(pcts, key=pcts.get)
        note = f"{low} {pcts[low]:.1f}%" if len(pcts) > 1 else f"{pcts[low]:.1f}%"
        if pcts[low] < threshold:
            return False, None, ("lowest: " + note) if len(pcts) > 1 else note
        days = sorted({c["date"] for c in hist if c["block"] == block and c["date"]})
        for day in days:  # first snapshot where every metric was at or above the threshold
            s = _latest_cells(hist, block, metrics, day)
            if len(s) == len(snap) and all(100 * c["covered"] / c["total"] >= threshold for c in s.values()):
                return True, day, note
        return True, None, note
    if kind == "no_open_critical":
        crit = [b for b in data["bugs"] if b["block"] == block and b["severity"] == "S1"]
        open_ = [b for b in crit if b["status"] in UNRESOLVED]
        if open_:
            return False, None, f"{len(open_)} open S1: " + ", ".join(b["id"] for b in open_[:3])
        closed = [b["closed"] for b in crit if b["closed"]]
        return True, max(closed) if closed else None, "no S1 bugs open"
    return None, None, ""


def gate_matrix(data: dict, as_of: dt.date) -> dict:
    """Every block against every gate: done, in progress, at risk or not started.

    Automatic gates are decided by the data; gates.csv gives the manual gates' status and the
    due date of anything not yet done. A gate that is not done and is due within
    `gate_risk_days` (or overdue) counts as at risk.
    """
    cfg = data["config"]
    risk_by = as_of + dt.timedelta(days=cfg["settings"]["gate_risk_days"])
    blocks = sorted({r["block"] for k in ("runs", "coverage", "bugs", "testplan") for r in data[k]})
    summary = Counter()
    rows = []
    for block in blocks:
        cells = []
        for g in cfg["gates"]:
            manual = data["gates"].get((block, g["id"]), {})
            met, date, note = (None, None, manual.get("note", ""))
            if g.get("auto"):
                met, date, note = _gate_auto(data, block, g)
                if manual.get("note"):
                    note = manual["note"]
            if met is True or (not g.get("auto") and manual.get("status") == "done"):
                status = "done"
                # gates.csv's date is a due date unless the row itself says the gate is done
                date = date or (manual.get("date") if manual.get("status") == "done" else None)
                due = False
            else:
                due_date = manual.get("date")
                status = manual.get("status") if manual.get("status") not in (None, "done") else (
                    "in_progress" if met is False else "not_started")
                if due_date and due_date <= risk_by:
                    status = "at_risk"
                date, due = due_date, bool(due_date)
            summary[status] += 1
            cells.append({"s": status, "d": date.isoformat() if date else None, "due": due,
                          "note": note, "auto": bool(g.get("auto"))})
        rows.append({"block": block, "cells": cells, "done": sum(c["s"] == "done" for c in cells)})
    return {"gates": [{"id": g["id"], "name": g["name"], "auto": bool(g.get("auto"))} for g in cfg["gates"]],
            "rows": rows, "summary": {s: summary[s] for s in GATE_STATES},
            "total": sum(summary.values()), "risk_days": cfg["settings"]["gate_risk_days"]}


def workload(data: dict) -> dict | None:
    """Open work per person: testplan items not passing, unresolved bugs and failing tests.

    Meant to spot overload and plan cover, not to rank people: people are listed by name and
    flagged only when far above the team average.
    """
    if not data.get("owners"):
        return None
    cfg = data["config"]
    owner_of = owner_lookup(data["owners"])
    block_ss = {}
    for r in data["runs"]:
        block_ss.setdefault(r["block"], hierarchy_path(r, cfg["block_subsystem"])[0])

    def block_owner(block):
        return owner_of(block_ss.get(block, cfg["block_subsystem"].get(block, UNGROUPED)), block)

    load = defaultdict(Counter)
    for t in data["testplan"]:
        if t["status"] != "passing":
            load[block_owner(t["block"])]["plan"] += 1
    for b in data["bugs"]:
        if b["status"] in UNRESOLVED:
            load[b.get("owner") or block_owner(b["block"])]["bugs"] += 1
    order = run_order(data["runs"])
    latest = order[-1][0] if order else None
    failing = {}
    for r in data["runs"]:
        if r["run_id"] != latest:
            continue
        key = (*hierarchy_path(r, cfg["block_subsystem"]), r["test"])
        if r["status"] != "PASS":
            failing[key] = True
    for (ss, mod, inst, test) in failing:
        load[owner_of(ss, mod, inst, test)]["debug"] += 1
    names = {o["owner"] for o in data["owners"]} | set(load)
    people = []
    for name in sorted(names, key=lambda n: (n == UNASSIGNED, n.lower())):
        c = load[name]
        people.append({"owner": name, "plan": c["plan"], "bugs": c["bugs"], "debug": c["debug"],
                       "total": c["plan"] + c["bugs"] + c["debug"]})
    team = [p for p in people if p["owner"] != UNASSIGNED]
    mean = sum(p["total"] for p in team) / len(team) if team else 0
    factor = cfg["settings"]["overload_factor"]
    for p in people:
        p["over"] = p["owner"] != UNASSIGNED and p["total"] > factor * mean and p["total"] - mean >= 5  # ignore small-number noise
    return {"people": people, "mean": mean, "factor": factor}


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def triage_stats(rows: list, as_of: dt.date, weeks: int) -> dict | None:
    """Hours from a regression failure to a root cause being assigned, for the whole team."""
    if not rows:
        return None
    now = dt.datetime.combine(as_of, dt.time(23, 59))
    hours = lambda r: (r["triaged_at"] - r["failed_at"]).total_seconds() / 3600
    points = []
    for w in range(weeks - 1, -1, -1):
        end = as_of - dt.timedelta(days=7 * w)
        start = end - dt.timedelta(days=7)
        done = [hours(r) for r in rows if r["triaged_at"] and start < r["triaged_at"].date() <= end]
        points.append({"date": end.isoformat(), "median": _median(done), "count": len(done)})
    recent_from = as_of - dt.timedelta(days=28)
    recent = [r for r in rows if r["triaged_at"] and r["triaged_at"].date() > recent_from]
    by_block = defaultdict(list)
    for r in recent:
        by_block[r["block"]].append(hours(r))
    waiting = sorted(({"id": r["id"], "block": r["block"], "signature": r["signature"],
                       "age_h": round((now - r["failed_at"]).total_seconds() / 3600, 1)}
                      for r in rows if not r["triaged_at"]), key=lambda r: -r["age_h"])
    return {"weeks": points, "median_recent": _median([hours(r) for r in recent]), "recent_count": len(recent),
            "by_block": [{"block": b, "median": _median(v), "count": len(v)} for b, v in sorted(by_block.items())],
            "waiting": waiting}


def worklog_stats(rows: list, weeks: int) -> dict | None:
    """Planned vs unplanned hours per week for the team, and what the unplanned time went on."""
    if not rows:
        return None
    by_week = defaultdict(Counter)
    for r in rows:
        by_week[r["week_end"]][r["kind"]] += r["hours"]
    ends = sorted(by_week)[-weeks:]
    latest = ends[-1]
    labels = Counter()
    for r in rows:
        if r["week_end"] == latest:
            labels[(r["kind"], r["label"])] += r["hours"]
    return {"weeks": [{"date": d.isoformat(), "planned": by_week[d]["planned"], "unplanned": by_week[d]["unplanned"]} for d in ends],
            "labels": [{"kind": k, "label": l, "hours": h} for (k, l), h in labels.most_common()],
            "people": len({r["owner"] for r in rows if r["week_end"] == latest})}


def scorecards(data: dict, gates: dict, load: dict | None, as_of: dt.date) -> list | None:
    """One card per person: readiness of the blocks they own, their own activity over the last
    `scorecard_weeks` compared with the weeks before, open bugs, and tests plus assertions added
    per week over `sparkline_weeks`. Listed by name; each person is compared with themselves.
    """
    if not data.get("owners"):
        return None
    cfg = data["config"]
    span, spark = cfg["settings"]["scorecard_weeks"], cfg["settings"]["sparkline_weeks"]
    owner_of = owner_lookup(data["owners"])
    block_ss = {}
    for r in data["runs"]:
        block_ss.setdefault(r["block"], hierarchy_path(r, cfg["block_subsystem"])[0])
    readiness = {row["block"]: row["done"] / len(row["cells"]) for row in gates["rows"] if row["cells"]}
    scopes = defaultdict(list)
    for o in data["owners"]:
        scopes[o["owner"]].append(o["scope"])
    blocks_of = defaultdict(set)
    for block in readiness:
        blocks_of[owner_of(block_ss.get(block, cfg["block_subsystem"].get(block, UNGROUPED)), block)].add(block)
    for o in data["owners"]:  # an instance owner works on that module too (a single test does not count)
        mod = o["scope"].split("/")[0]
        if o["scope"].count("/") == 1 and mod in readiness:
            blocks_of[o["owner"]].add(mod)
    open_bugs = {p["owner"]: p["bugs"] for p in (load or {}).get("people", [])}
    recent_from = as_of - dt.timedelta(days=7 * span)
    prior_from = as_of - dt.timedelta(days=14 * span)
    spark_ends = [as_of - dt.timedelta(days=7 * w) for w in range(spark - 1, -1, -1)]
    cards = []
    for name in sorted(scopes, key=str.lower):
        rows = [a for a in data.get("activity", []) if a["owner"] == name]
        recent = {m: sum(a[m] for a in rows if recent_from < a["week_end"] <= as_of) for m in ACTIVITY_METRICS}
        prior = {m: sum(a[m] for a in rows if prior_from < a["week_end"] <= recent_from) for m in ACTIVITY_METRICS}
        if data.get("checkins"):
            mine = [c["time"].date() for c in data["checkins"] if c["owner"] == name]
            recent["checkins"] = sum(1 for d in mine if recent_from < d <= as_of)
            prior["checkins"] = sum(1 for d in mine if prior_from < d <= recent_from)
        weekly = []
        for end in spark_ends:
            start = end - dt.timedelta(days=7)
            weekly.append(sum(a["tests_added"] + a["assertions_added"] for a in rows if start < a["week_end"] <= end))
        blocks = sorted(blocks_of.get(name, ()))
        cards.append({
            "owner": name, "scopes": sorted(scopes[name]), "blocks": blocks,
            "readiness": (sum(readiness[b] for b in blocks) / len(blocks)) if blocks else None,
            "recent": recent, "prior": prior if any(prior.values()) else None,
            "open_bugs": open_bugs.get(name, 0), "has_activity": bool(rows),
            "spark": weekly, "spark_ends": [e.isoformat() for e in spark_ends],
        })
    return cards


def build_payload(data: dict, home: str | None = None) -> dict:
    order = run_order(data["runs"])
    data["as_of"] = dt.date.fromisoformat(data["config"]["as_of"]) if data["config"].get("as_of") else order[-1][1]
    blocks = sorted({r["block"] for k in ("runs", "coverage", "bugs", "testplan") for r in data[k]})
    cfg = data["config"]
    gates = gate_matrix(data, data["as_of"])
    load = workload(data)
    return {
        "project": cfg.get("project", "SoC"),
        "as_of": data["as_of"].isoformat(),
        "latest_run": order[-1][0],
        "current_milestone": cfg.get("current_milestone"),
        "milestones": [{"name": m["name"], "date": m.get("date", "")} for m in cfg.get("milestones", [])],
        "metrics": [m for m in METRICS if any(c["metric"] == m for c in data["coverage"])],
        "blockList": blocks,
        "scopes": {"all": summarize(data, None), **{b: summarize(data, b) for b in blocks}},
        "cells": [{k: c[k] for k in ("block", "metric", "covered", "total", "target")} for c in data["coverage"]],
        "bugList": [{**b, "opened": b["opened"].isoformat(),
                     "closed": b["closed"].isoformat() if b["closed"] else ""} for b in data["bugs"]],
        "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "window": cfg["settings"]["intermittent_window"],
        "stale_after_days": cfg["settings"]["stale_after_days"],
        "sources": [*cfg["files"].values(), "config.json"],
        "home": home,
        "regression_href": None,
        "need": current_milestone(cfg)["need"],
        "gates": gates,
        "scorecard_weeks": cfg["settings"]["scorecard_weeks"],
        "team": {"workload": load,
                 "scorecards": scorecards(data, gates, load, data["as_of"]),
                 "triage": triage_stats(data["triage"], data["as_of"], cfg["settings"]["weeks"]),
                 "worklog": worklog_stats(data["worklog"], cfg["settings"]["weeks"])},
        # block -> its module node on the regression page, so block links land in the right place
        "block_nodes": {r["block"]: node_slug(hierarchy_path(r, cfg["block_subsystem"])[:2]) for r in data["runs"]},
    }


def project_card(payload: dict, href: str) -> dict:
    """The one-line summary of a project that the overview page shows."""
    top = payload["scopes"]["all"]
    current = next((m for m in top["signoff"] if m["name"] == payload["current_milestone"]), None)
    due = next((m["date"] for m in payload["milestones"] if m["name"] == payload["current_milestone"]), "")
    last_run = top["trend"][-1]
    return {
        "name": payload["project"], "href": href, "as_of": payload["as_of"],
        "latest_run": payload["latest_run"], "latest_date": last_run["date"],
        "blocks": len(payload["blockList"]),
        "rates": [t["rate"] for t in top["trend"]],
        "rate": last_run["rate"], "sims": last_run["total"],
        "cov_met": top["coverage"]["cells_met"], "cov_cells": top["coverage"]["cells"],
        "bugs": top["bugs"]["unresolved"],
        "tp_passing": top["testplan"]["totals"]["passing"], "tp_items": top["testplan"]["items"],
        "milestone": current["name"] if current else None, "due": due,
        "checks_ok": sum(c["ok"] for c in current["checks"]) if current else 0,
        "checks": len(current["checks"]) if current else 0,
        "failing": [c["label"] for c in current["checks"] if not c["ok"]] if current else [],
        "met": bool(current and current["met"]),
        "stale_after_days": payload["stale_after_days"],
        "forecast": top["forecast"],
        # for the overview's run waveform
        "need": payload["need"], "runs": [t["run"] for t in top["trend"]], "dates": [t["date"] for t in top["trend"]],
        "gates": {"done": payload["gates"]["summary"]["done"], "at_risk": payload["gates"]["summary"]["at_risk"],
                  "total": payload["gates"]["total"]},
    }


def owner_rows(project: str, href: str, reg: dict, team_href: str | None = None) -> list[dict]:
    """Each owner's latest week in one project, for the cross-project owner table."""
    if not reg.get("owners") or not reg["weeks"]:
        return []
    week = reg["weeks"][-1]
    rows = []
    for o in reg["owners"]["list"]:
        if o["owner"] == UNASSIGNED:
            continue
        x = o["weeks"][-1]
        rows.append({"owner": o["owner"], "project": project, "href": href, "week_end": week["end"],
                     "first_week": week["s"] is None, "tp_s": x["tp_s"], "tp_e": x["tp_e"], "ran_e": x["ran_e"],
                     "target": x["target"], "new_fail": x["new_fail"], "fixed": x["fixed"],
                     "stuck": x["stuck"], "oldest": x["oldest"], "bug_unresolved": x["bug_unresolved"],
                     "forecast": o["forecast"],
                     "person_href": f"{team_href}#{slugify(o['owner'])}" if team_href else None})
    return rows


# --------------------------------------------------------------------------- rendering

def render(payload: dict, fragment: bool = False) -> str:
    return _render("project.html", f"{payload['project']} Verification", payload, fragment)


def render_member(payload: dict, fragment: bool = False) -> str:
    return _render("member.html", f"{payload['project']} Team", payload, fragment)


def render_regression(payload: dict, fragment: bool = False) -> str:
    return _render("regression.html", f"{payload['project']} Regression", payload, fragment)


def render_overview(overview: dict, fragment: bool = False) -> str:
    return _render("overview.html", overview["title"], overview, fragment)


def _render(template_name: str, title: str, payload: dict, fragment: bool) -> str:
    template = (TEMPLATES / template_name).read_text()
    template = template.replace("/*__CSS__*/", (TEMPLATES / "base.css").read_text())
    template = template.replace("/*__VIZ__*/", (TEMPLATES / "viz.js").read_text())
    head, body = template.split("<!--BODY-->", 1)
    blob = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    head = head.replace("__TITLE__", _html_escape(title))
    body = body.replace("__SOCDASH_DATA__", blob)
    if fragment:
        return head + body
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
            f"{head}</head>\n<body>\n{body}</body>\n</html>\n")


def _html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# --------------------------------------------------------------------------- log collection

RE_TEST = re.compile(r"(?:\+UVM_TESTNAME=|Running test\s+)([A-Za-z_]\w*)")
RE_SEED = re.compile(r"(?:ntb_random_seed|sv_seed|svseed|\+seed)\s*[=\s]\s*(\d+)", re.I)
RE_COUNT = re.compile(r"^\s*(UVM_ERROR|UVM_FATAL)\s*:\s*(\d+)\s*$", re.M)
RE_MSG = re.compile(r"^(UVM_ERROR|UVM_FATAL)\s+\S+\(\d+\)\s*@\s*[\d.]+\s*\w*:\s*\S+\s*\[([^\]]+)\]\s*(.*)$", re.M)
RE_MSG_LOOSE = re.compile(r"^(UVM_ERROR|UVM_FATAL)\b.*?\[([^\]]+)\]\s*(.*)$", re.M)
RE_CPU = re.compile(r"CPU Time:\s*([\d.]+)\s*seconds", re.I)


def normalize_message(msg: str) -> str:
    msg = re.sub(r"0x[0-9a-fA-F_]+|'h[0-9a-fA-F_]+", "<HEX>", msg)
    msg = re.sub(r"\b\d+(\.\d+)?\b", "<N>", msg)
    return re.sub(r"\s+", " ", msg).strip()[:120]


def parse_log(text: str) -> dict:
    """Classify one simulation log. Returns test, seed, status, duration_s, signature."""
    test = RE_TEST.search(text)
    seed = RE_SEED.search(text)
    counts = {k: int(v) for k, v in RE_COUNT.findall(text)}
    cpu = RE_CPU.search(text)
    first = RE_MSG.search(text) or RE_MSG_LOOSE.search(text)
    if "[PH_TIMEOUT]" in text or "TIMEOUT" in (first.group(2) if first else ""):
        status = "TIMEOUT"
    elif not counts:
        status = "ERROR"  # no report summary: crash, compile failure or killed job
    elif counts.get("UVM_FATAL", 0) or counts.get("UVM_ERROR", 0):
        status = "FAIL"
    else:
        status = "PASS"
    signature = ""
    if status != "PASS":
        if first:
            signature = f"[{first.group(2)}] {normalize_message(first.group(3))}".strip()
        elif status == "ERROR":
            signature = "no UVM report summary (crash or killed)"
    return {
        "test": test.group(1) if test else "",
        "seed": seed.group(1) if seed else "",
        "status": status,
        "duration_s": cpu.group(1) if cpu else "",
        "signature": signature,
    }


LAYOUT_LEVELS = ("subsystem", "block", "instance")


def collect(logs: Path, run_id: str, date: str, out: Path, block: str | None, pattern: str,
            layout: str = "block") -> int:
    """Append one row per log file to a regression CSV.

    `layout` names the folders between `logs` and each log file, e.g. "subsystem/block/instance"
    for logs/<subsystem>/<block>/<instance>/<test>.log. Levels may be any of subsystem,
    block and instance, and block is required.
    """
    _date(date, "--date")
    levels = [x for x in layout.split("/") if x]
    if "block" not in levels or any(x not in LAYOUT_LEVELS for x in levels) or len(set(levels)) != len(levels):
        raise InputError(f"--layout '{layout}': use folder levels from {', '.join(LAYOUT_LEVELS)}, including block")
    files = sorted(Path(logs).rglob(pattern))
    if not files:
        raise InputError(f"{logs}: no files match '{pattern}'")
    wanted = list(REGRESSION_COLS) + [x for x in ("subsystem", "instance") if x in levels]
    if out.exists() and out.stat().st_size:
        with out.open(newline="") as f:
            header = next(csv.reader(f), [])
        missing = [c for c in wanted if c not in header]
        if missing:
            raise InputError(f"{out}: existing header lacks column(s) {', '.join(missing)} needed by --layout; "
                             f"add them to the header or write to a new file")
        new = False
    else:
        header, new = wanted, True
    with out.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore", restval="")
        if new:
            w.writeheader()
        for path in files:
            res = parse_log(path.read_text(errors="replace"))
            folders = path.relative_to(logs).parts[:-1]
            if len(folders) < len(levels) and not block:
                raise InputError(f"{path}: expected {len(levels)} folder level(s) ({'/'.join(levels)}) above the log")
            row = dict(zip(levels, folders))
            if block:
                row["block"] = block
            w.writerow({**row, "run_id": run_id, "date": date, "test": res["test"] or path.stem,
                        "seed": res["seed"], "status": res["status"], "duration_s": res["duration_s"],
                        "signature": res["signature"]})
    return len(files)


# --------------------------------------------------------------------------- CLI

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build the HTML dashboard")
    b.add_argument("--data", type=Path, default=HERE / "projects" / "orion_soc",
                   help="project folder with config.json and the CSV files")
    b.add_argument("--out", type=Path, default=Path("dashboard.html"))
    b.add_argument("--fragment", action="store_true", help="omit <html>/<head>/<body> for embedding")
    b.add_argument("--fail-on-signoff", action="store_true",
                   help="exit 2 if the current milestone's sign-off criteria are not met")

    a = sub.add_parser("build-all", help="build every project's dashboard plus an overview page")
    a.add_argument("--projects", type=Path, default=HERE / "projects",
                   help="folder whose subfolders are projects (each with a config.json)")
    a.add_argument("--out", type=Path, default=Path("site"), help="output folder")
    a.add_argument("--title", default="SoC verification portfolio", help="overview page title")
    a.add_argument("--fail-on-signoff", action="store_true",
                   help="exit 2 if any project's current milestone criteria are not met")

    c = sub.add_parser("collect", help="append results from UVM logs to regression_runs.csv")
    c.add_argument("--logs", type=Path, required=True, help="folder of logs; first subfolder is the block")
    c.add_argument("--run-id", required=True)
    c.add_argument("--date", required=True, help="YYYY-MM-DD")
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--block", help="use this block name for every log instead of the subfolder")
    c.add_argument("--layout", default="block",
                   help="folder levels above each log, e.g. subsystem/block/instance (default: block)")
    c.add_argument("--pattern", default="*.log")

    args = p.parse_args(argv)
    try:
        if args.cmd == "collect":
            n = collect(args.logs, args.run_id, args.date, args.out, args.block, args.pattern, args.layout)
            print(f"Appended {n} result(s) to {args.out}")
            return 0
        if args.cmd == "build-all":
            return build_all(args.projects, args.out, args.title, args.fail_on_signoff)
        data = load(args.data)
        payload = build_payload(data)
        reg_out = args.out.with_name(f"{args.out.stem}-regression{args.out.suffix or '.html'}")
        team_out = args.out.with_name(f"{args.out.stem}-team{args.out.suffix or '.html'}")
        team = build_member_payload(data, {"project": args.out.name, "regression": reg_out.name})
        payload["regression_href"] = reg_out.name
        payload["team_href"] = team_out.name if team else None
        args.out.write_text(render(payload, args.fragment))
        reg_out.write_text(render_regression(build_regression_payload(
            data, {"project": args.out.name, "team": team_out.name if team else None}), args.fragment))
        print(f"Wrote {reg_out}")
        if team:
            team_out.write_text(render_member(team, args.fragment))
            print(f"Wrote {team_out}")
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    print(f"Wrote {args.out}")
    current = print_summary(payload)
    if args.fail_on_signoff and current and not current["met"]:
        return 2
    return 0


def print_summary(payload: dict):
    top = payload["scopes"]["all"]
    rate = top["trend"][-1]["rate"]
    print(f"{payload['project']}: run {payload['latest_run']}, as of {payload['as_of']}")
    print(f"  pass rate {rate:.1%}  |  coverage cells at target {top['coverage']['cells_met']}/{top['coverage']['cells']}"
          f"  |  unresolved S1 {top['bugs']['unresolved']['S1']}, S2 {top['bugs']['unresolved']['S2']}")
    current = next((m for m in top["signoff"] if m["name"] == payload["current_milestone"]), None)
    if current:
        ok = sum(c["ok"] for c in current["checks"])
        print(f"  {current['name']} sign-off: {ok}/{len(current['checks'])} criteria met")
        for chk in current["checks"]:
            print(f"    [{'x' if chk['ok'] else ' '}] {chk['label']}: {chk['actual']} (need {chk['need']})")
    return current


def build_all(projects_root: Path, out: Path, title: str, fail_on_signoff: bool = False) -> int:
    """Build <out>/index.html (overview) and <out>/<project-slug>.html for each project.

    A project whose inputs are broken still appears on the overview, marked with the
    error, so one bad file does not hide every other project. Returns the exit code.
    """
    out.mkdir(parents=True, exist_ok=True)
    cards, errors, unmet, used, owners = [], 0, 0, set(), []
    for folder in discover_projects(projects_root):
        slug = slugify(folder.name)
        while slug in used:
            slug += "-x"
        used.add(slug)
        href, reg_href, team_href = f"{slug}.html", f"{slug}-regression.html", f"{slug}-team.html"
        try:
            data = load(folder)
            payload = build_payload(data, home="index.html")
            team = build_member_payload(data, {"home": "index.html", "project": href, "regression": reg_href})
            if team is None:
                team_href = None
            reg = build_regression_payload(data, {"home": "index.html", "project": href, "team": team_href})
        except InputError as e:
            errors += 1
            print(f"error: {folder.name}: {e}", file=sys.stderr)
            cards.append({"name": folder.name, "href": None, "error": str(e)})
            continue
        payload["regression_href"] = reg_href
        payload["team_href"] = team_href
        (out / href).write_text(render(payload))
        (out / reg_href).write_text(render_regression(reg))
        if team is not None:
            (out / team_href).write_text(render_member(team))
        card = project_card(payload, href)
        card["regression_href"] = reg_href
        card["team_href"] = team_href
        owners.extend(owner_rows(payload["project"], reg_href, reg, team_href))
        cards.append(card)
        unmet += not card["met"]
        print_summary(payload)
    overview = {"title": title, "projects": cards, "owners": owners,
                "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    (out / "index.html").write_text(render_overview(overview))
    print(f"Wrote {out / 'index.html'} and {len(cards) - errors} project page(s)")
    if errors:
        return 1
    return 2 if fail_on_signoff and unmet else 0


if __name__ == "__main__":
    sys.exit(main())
