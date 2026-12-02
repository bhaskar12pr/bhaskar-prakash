`include "soc_defines.svh"

// Round-robin arbiter. The grant is locked while it is not acknowledged, so
// a granted request stays granted until its handshake completes.
module rr_arbiter #(
  parameter int unsigned N = 4
) (
  input  logic         clk,
  input  logic         rst_n,
  input  logic [N-1:0] req,
  input  logic         ack,      // granted request accepted this cycle
  output logic [N-1:0] gnt,      // one-hot
  output logic [$clog2(N)-1:0] gnt_idx
);
  logic [N-1:0] mask_q, mask_d;
  logic [N-1:0] gnt_q;
  logic         locked_q, locked_d;
  logic [N-1:0] gnt_new;

  function automatic logic [N-1:0] lowest_set(logic [N-1:0] v);
    return v & (~v + 1'b1);
  endfunction

  always_comb begin
    logic [N-1:0] masked;
    masked  = req & mask_q;
    gnt_new = (|masked) ? lowest_set(masked) : lowest_set(req);
    gnt     = locked_q ? gnt_q : gnt_new;
  end

  always_comb begin
    gnt_idx = '0;
    for (int unsigned i = 0; i < N; i++) begin
      if (gnt[i]) gnt_idx = i[$clog2(N)-1:0];
    end
  end

  // After a grant is accepted, prefer the requesters above it next time.
  assign mask_d   = (|gnt && ack) ? ~(gnt | (gnt - 1'b1)) : mask_q;
  assign locked_d = |gnt && !ack;

  `FF(mask_q,   mask_d,   '1)
  `FF(locked_q, locked_d, 1'b0)
  `FF(gnt_q,    gnt,      '0)

`ifndef SYNTHESIS
  `ASSERT(a_gnt_onehot,   $onehot0(gnt))
  `ASSERT(a_gnt_has_req,  |gnt |-> |(gnt & req))
  `ASSERT(a_lock_holds,   locked_q |-> gnt == gnt_q)
`endif

  if (N < 2) begin : g_bad_param
    $error("rr_arbiter: N must be >= 2, got %0d", N);
  end
endmodule
