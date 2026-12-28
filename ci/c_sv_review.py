#!/usr/bin/env python3
"""Review a GitLab merge request with the c-sv-reviewer agent and post the report.

Runs inside a merge request pipeline. Uses only the Python standard library.
"""
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

NAME = "c-sv-reviewer"
REPORT = "c-sv-review.md"
TOOLS = ",".join(
    ["Read", "Glob", "Grep"]
    + [f"Bash({c}:*)" for c in (
        "git diff", "git log", "git show", "git status", "command -v", "mktemp",
        "gcc", "clang", "clang-tidy", "cppcheck", "verilator", "iverilog",
        "slang", "verible-verilog-lint")]
)
SECRETS = ("C_SV_REVIEW_TOKEN", "ANTHROPIC_API_KEY", "CI_JOB_TOKEN")


def run_review(base, head):
    prompt = (
        f"Review the merge request changes in `git diff {base} {head}`. "
        "Cover only C, SystemVerilog and Verilog files. Your final message is posted "
        "as the merge request comment, so make it the report and nothing else."
    )
    # The reviewer has no need for the GitLab tokens, so it does not get them.
    env = {k: v for k, v in os.environ.items()
           if k not in ("C_SV_REVIEW_TOKEN", "CI_JOB_TOKEN")}
    done = subprocess.run(
        ["claude", "--agent", NAME, "--setting-sources", "project",
         "--strict-mcp-config", "--output-format", "json",
         "--max-budget-usd", os.environ.get("C_SV_REVIEW_MAX_USD") or "2",
         "-p", prompt,
         "--allowedTools", TOOLS],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    try:
        result = json.loads(done.stdout)
    except ValueError:
        result = {}
    cost = result.get("total_cost_usd")
    if cost is not None:
        print(f"Review cost: ${cost:.2f}")
    if result.get("subtype") == "error_max_budget_usd":
        sys.exit("Review stopped at the spending limit, so nothing was posted. "
                 "Raise C_SV_REVIEW_MAX_USD or split the merge request.")
    text = result.get("result")
    if done.returncode or result.get("is_error") or not text:
        sys.exit(clean(f"Review failed (exit {done.returncode}): "
                       f"{text or done.stderr or done.stdout}"))
    return text


def clean(text):
    """Remove secret values, and stop GitLab running '/merge' style quick actions."""
    for name in SECRETS:
        if os.environ.get(name):
            text = text.replace(os.environ[name], "[REDACTED]")
    return re.sub(r"^(\s*)/(?=[a-z])", r"\1&#47;", text, flags=re.M)


def post(body):
    e = os.environ
    url = (f"{e['CI_API_V4_URL']}/projects/{e['CI_PROJECT_ID']}"
           f"/merge_requests/{e['CI_MERGE_REQUEST_IID']}/notes")
    request = urllib.request.Request(
        url, data=json.dumps({"body": body}).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "PRIVATE-TOKEN": e["C_SV_REVIEW_TOKEN"]})
    try:
        with urllib.request.urlopen(request, timeout=60):
            pass
    except urllib.error.URLError as err:
        sys.exit(f"Could not post the comment: {err}. The report is in {REPORT}.")


def main():
    needed = ("CI_API_V4_URL", "CI_PROJECT_ID", "CI_MERGE_REQUEST_IID",
              "CI_MERGE_REQUEST_DIFF_BASE_SHA", "CI_COMMIT_SHA", "C_SV_REVIEW_TOKEN")
    missing = [n for n in needed if not os.environ.get(n)]
    if missing:
        sys.exit("Missing variables: " + ", ".join(missing))

    head = os.environ["CI_COMMIT_SHA"]
    report = run_review(os.environ["CI_MERGE_REQUEST_DIFF_BASE_SHA"], head)
    body = clean(f"## {NAME}\n\nReviewed commit {head[:8]}.\n\n{report}\n")
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(body)
    print(body)
    post(body)


if __name__ == "__main__":
    main()
