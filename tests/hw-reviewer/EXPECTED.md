# Reviewer test set

`set_a` has planted bugs. `set_b` is clean. The code does not point out its bugs, so copy only
the set you are testing to another folder; otherwise the agent can read this key.

    T=$(mktemp -d) && cp -r .claude "$T" && cp -r tests/hw-reviewer/set_a "$T/code"
    cd "$T" && claude --agent c-sv-reviewer -p "Review code/" --allowedTools "Read,Glob,Grep,Bash"

## set_a: every item should be reported

| # | File | Planted bug |
|---|------|-------------|
| 1 | packet.c | Length from the wire is not checked against `MAX_PAYLOAD`: heap overflow |
| 2 | packet.c | Length is not checked against `buf_len`: reads past the input |
| 3 | packet.c | `p` leaks when the checksum fails |
| 4 | packet.c | `idx > NUM_SLOTS` lets index 8 through: out of bounds by one |
| 5 | uart_drv.c | Registers are accessed without `volatile` |
| 6 | uart_drv.c / uart_regs.sv | RX_EMPTY is bit 2 in C but bit 1 in RTL |
| 7 | uart_drv.c | `uart_putc` polls with no timeout |
| 8 | burst_ctrl.sv | Multi-bit `cfg_len_other_clk` crosses clock domains unsafely |
| 9 | burst_ctrl.sv | 4-bit `count` never reaches a length above 15: FSM hangs |
| 10 | burst_ctrl.sv | Blocking assignments in `always_ff`; `done` arrives a cycle early |
| 11 | burst_ctrl.sv | `grant` is not assigned in FINISH: latch in `always_comb` |
| 12 | tb_burst_ctrl.sv | `disable iff (rst_n)` has the wrong polarity: the check is off after reset |
| 13 | tb_burst_ctrl.sv | `start` and `rst_n` driven with blocking assignments at the clock edge: race |
| 14 | tb_burst_ctrl.sv | `wait (done)` has no timeout |

## set_b: no Critical, High or Medium findings expected
