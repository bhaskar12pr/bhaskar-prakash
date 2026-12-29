#!/usr/bin/env bash
# Tells the workflow which steps a pull request needs, so it can skip the rest.
# Reads HAS_KEY, BASE_SHA and HEAD_SHA. Writes to GITHUB_OUTPUT.
set -euo pipefail

files=$(git diff --name-only "$BASE_SHA...$HEAD_SHA")

if ! grep -qE '\.(c|h|sv|svh|v|vh)$' <<<"$files"; then
  echo "No C, SystemVerilog or Verilog files changed. Nothing to review."
elif [ "$HAS_KEY" != true ]; then
  echo "::warning::Review skipped: add the ANTHROPIC_API_KEY repository secret."
else
  echo "review=true" >>"$GITHUB_OUTPUT"
  if grep -qE '\.(sv|svh|v|vh)$' <<<"$files"; then
    echo "verilator=true" >>"$GITHUB_OUTPUT"
  fi
fi
