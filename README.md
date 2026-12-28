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

### Run it on GitLab merge requests

The reviewer runs as its own CI job, separate from Codex or any other reviewer, and
adds one comment per pipeline. It never blocks a merge.

1. Copy `.claude/agents/c-sv-reviewer.md` and the `ci/` folder into the GitLab repo.
2. Add to `.gitlab-ci.yml`:

       include:
         - local: ci/c-sv-review.gitlab-ci.yml

3. Create an access token **named `c-sv-reviewer`** with scope `api` and role
   Reporter (project **Settings > Access tokens**). Comments appear under that name.
4. In **Settings > CI/CD > Variables**, add two masked variables:
   `C_SV_REVIEW_TOKEN` (that token) and `ANTHROPIC_API_KEY`. Leave "Protected" off,
   or the job cannot see them on ordinary branches.

The job installs Verilator on the runner for SystemVerilog checks, and stops a review
that reaches $2. Change `C_SV_REVIEW_MAX_USD` in the job file to raise or lower that.

Each report is also saved for 90 days as the job artifact `c-sv-review.md`.
Test the script with `python3 -m unittest tests/test_c_sv_review.py`.
