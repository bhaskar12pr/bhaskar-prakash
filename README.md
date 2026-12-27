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
