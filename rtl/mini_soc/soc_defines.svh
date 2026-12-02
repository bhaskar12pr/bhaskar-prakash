// Common macros (lowRISC-style). Included by every mini_soc file.
`ifndef SOC_DEFINES_SVH
`define SOC_DEFINES_SVH

// Flop with async active-low reset: `FF(q, d, reset_value)
`define FF(q, d, rst_val) \
  always_ff @(posedge clk or negedge rst_n) begin \
    if (!rst_n) q <= (rst_val); \
    else        q <= (d); \
  end

// Concurrent assertion clocked on clk, disabled in reset.
`define ASSERT(name, prop) \
  name: assert property (@(posedge clk) disable iff (!rst_n) (prop)) \
    else $error("assertion %m failed");

`endif
