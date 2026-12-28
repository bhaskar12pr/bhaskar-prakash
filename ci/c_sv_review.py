#!/usr/bin/env python3
"""Review a GitHub pull request with the c-sv-reviewer agent and post the report.

Runs in .github/workflows/c-sv-review.yml. Uses only the Python standard library.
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
MAX_COMMENT = 60000  # GitHub rejects comments above 65536 characters
TOOLS = ",".join(
    ["Read", "Glob", "Grep"]
    + [f"Bash({c}:*)" for c in (
        "git diff", "git log", "git show", "git status", "command -v", "mktemp",
        "gcc", "clang", "clang-tidy", "cppcheck", "verilator", "iverilog",
        "slang", "verible-verilog-lint")]
)
SECRETS = ("REVIEW_TOKEN", "ANTHROPIC_API_KEY")


def run_review(base, head):
    prompt = (
        f"Review the pull request changes in `git diff {base}...{head}`. "
        "Cover only C, SystemVerilog and Verilog files. Your final message is posted "
        "as the pull request comment, so make it the report and nothing else."
    )
    # The reviewer has no need for the GitHub token, so it does not get it.
    env = {k: v for k, v in os.environ.items() if k != "REVIEW_TOKEN"}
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
                 "Raise C_SV_REVIEW_MAX_USD or split the pull request.")
    text = result.get("result")
    if done.returncode or result.get("is_error") or not text:
        sys.exit(clean(f"Review failed (exit {done.returncode}): "
                       f"{text or done.stderr or done.stdout}"))
    return text


def clean(text):
    """Remove secret values, and stop '@name' notifying people or starting other bots."""
    for name in SECRETS:
        if os.environ.get(name):
            text = text.replace(os.environ[name], "[REDACTED]")
    # Code blocks and spans never notify anyone, so they are left exactly as written.
    parts = re.split(r"(```.*?```|`[^`\n]*`)", text, flags=re.S)
    parts[::2] = [re.sub(r"@(?=\w)", "@\u200b", p) for p in parts[::2]]
    return "".join(parts)


def post(body):
    e = os.environ
    if len(body) > MAX_COMMENT:
        body = body[:MAX_COMMENT] + "\n\n_Cut short. The full report is in the job artifact._"
    url = (f"{e['GITHUB_API_URL']}/repos/{e['GITHUB_REPOSITORY']}"
           f"/issues/{e['PR_NUMBER']}/comments")
    request = urllib.request.Request(
        url, data=json.dumps({"body": body}).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {e['REVIEW_TOKEN']}"})
    try:
        with urllib.request.urlopen(request, timeout=60):
            pass
    except urllib.error.URLError as err:
        sys.exit(f"Could not post the comment: {err}. The report is in {REPORT}.")


def main():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("::warning::Review skipped: add the ANTHROPIC_API_KEY repository secret.")
        return
    needed = ("GITHUB_API_URL", "GITHUB_REPOSITORY", "PR_NUMBER", "BASE_SHA",
              "HEAD_SHA", "REVIEW_TOKEN")
    missing = [n for n in needed if not os.environ.get(n)]
    if missing:
        sys.exit("Missing variables: " + ", ".join(missing))

    head = os.environ["HEAD_SHA"]
    report = run_review(os.environ["BASE_SHA"], head)
    body = clean(f"## {NAME}\n\nReviewed commit {head[:8]}.\n\n{report}\n")
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(body)
    print(body)
    post(body)


if __name__ == "__main__":
    main()
