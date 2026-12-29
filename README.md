# bhaskar-prakash

## C and SystemVerilog review agent

`.claude/agents/c-sv-reviewer.md` is a Claude Code agent that reviews C and
SystemVerilog code and reports bugs. It is told never to edit your code.

In Claude Code, opened in this repo:

    Use the c-sv-reviewer agent to review multiplexer
    Use the c-sv-reviewer agent to review my uncommitted changes

To use it in every project, copy the file to `~/.claude/agents/`.

Reviewed code is sent to Claude. No other service is used. Installed tools such as
`gcc`, `clang-tidy` or `verilator` are used when present; none are required.

Test samples and the expected findings are in `tests/hw-reviewer/`.

### Your own rules (optional)

Put a `.c-sv-review.md` in the root of the repo being reviewed. Plain words are fine:

    # Rules
    - R1: malloc and free are banned.
    - R2: resets are active low and named rst_n.
    # Design facts
    - cfg_* inputs only change while the block is idle.
    # Accepted issues (do not report)
    - uart_putc polls without a timeout: the watchdog covers it.

### Run it on GitHub pull requests

`.github/workflows/c-sv-review.yml` reviews every pull request that touches C,
SystemVerilog or Verilog files, separately from Codex or any other reviewer. It adds
one comment per push, headed `c-sv-reviewer`, and does not block merging.

Setup: in **Settings > Secrets and variables > Actions**, add a repository secret named
`ANTHROPIC_API_KEY`. Until then the job runs but skips the review.

- Each review is paid. It stops at about $2; change `C_SV_REVIEW_MAX_USD` in the
  workflow to raise or lower that.
- Verilator is installed on the runner when SystemVerilog or Verilog files change.
- Pull requests from forks are not reviewed, because GitHub gives them no secrets.
- Anyone with write access to this repo could change the workflow and read the API key,
  so give write access only to people you trust with it.
- Each report is also kept for 90 days as the `c-sv-review` artifact.

Test the script with `python3 -m unittest tests/test_c_sv_review.py`.
