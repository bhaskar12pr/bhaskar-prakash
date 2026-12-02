`include "soc_defines.svh"

// NM x NUM_SLAVES crossbar. Each slave has its own round-robin arbiter and
// one outstanding transaction. Unmapped addresses are answered by the
// crossbar with RESP_DECERR.
module bus_xbar
  import soc_pkg::*;
#(
  parameter int unsigned NM = 3
) (
  input logic         clk,
  input logic         rst_n,
  simple_bus_if.slave  m_if [NM],          // from masters
  simple_bus_if.master s_if [NUM_SLAVES]   // to slaves
);
  localparam int unsigned NS = NUM_SLAVES;
  localparam int unsigned MW = $clog2(NM);

  // ---- flatten interface arrays (they cannot be indexed dynamically)
  logic [NM-1:0] m_valid, m_ready, m_rsp_valid;
  req_t          m_req     [NM];
  rsp_t          m_rsp     [NM];
  logic [NS-1:0] s_valid, s_ready, s_rsp_valid;
  req_t          s_req     [NS];
  rsp_t          s_rsp     [NS];

  for (genvar i = 0; i < NM; i++) begin : g_m
    assign m_valid[i]        = m_if[i].req_valid;
    assign m_req[i]          = m_if[i].req;
    assign m_if[i].req_ready = m_ready[i];
    assign m_if[i].rsp_valid = m_rsp_valid[i];
    assign m_if[i].rsp       = m_rsp[i];
  end

  for (genvar s = 0; s < NS; s++) begin : g_s
    assign s_if[s].req_valid = s_valid[s];
    assign s_if[s].req       = s_req[s];
    assign s_ready[s]        = s_if[s].req_ready;
    assign s_rsp_valid[s]    = s_if[s].rsp_valid;
    assign s_rsp[s]          = s_if[s].rsp;
  end

  // ---- address decode
  logic [NM-1:0] m_unmapped;
  logic [NM-1:0] m_to_slave [NS];

  always_comb begin
    for (int unsigned i = 0; i < NM; i++) begin
      automatic int unsigned tgt = decode_addr(m_req[i].addr);
      m_unmapped[i] = m_valid[i] && (tgt == NS);
      for (int unsigned s = 0; s < NS; s++) m_to_slave[s][i] = m_valid[i] && (tgt == s);
    end
  end

  // ---- per-slave arbitration and response routing
  logic [NM-1:0] gnt      [NS];
  logic [MW-1:0] gnt_idx  [NS];
  logic [NS-1:0] busy_q;
  logic [MW-1:0] owner_q  [NS];

  for (genvar s = 0; s < NS; s++) begin : g_arb
    logic fire;

    rr_arbiter #(.N(NM)) u_arb (
      .clk     (clk),
      .rst_n   (rst_n),
      .req     (busy_q[s] ? '0 : m_to_slave[s]),
      .ack     (fire),
      .gnt     (gnt[s]),
      .gnt_idx (gnt_idx[s])
    );

    assign s_valid[s] = |gnt[s];
    assign s_req[s]   = m_req[gnt_idx[s]];
    assign fire       = s_valid[s] && s_ready[s];

    always_ff @(posedge clk or negedge rst_n) begin
      if (!rst_n) begin
        busy_q[s]  <= 1'b0;
        owner_q[s] <= '0;
      end else if (fire) begin
        busy_q[s]  <= 1'b1;
        owner_q[s] <= gnt_idx[s];
      end else if (s_rsp_valid[s]) begin
        busy_q[s]  <= 1'b0;
      end
    end

`ifndef SYNTHESIS
    `ASSERT(a_rsp_only_when_busy, s_rsp_valid[s] |-> busy_q[s])
`endif
  end

  // ---- decode-error responder
  logic [NM-1:0] err_pending_q;
  `FF(err_pending_q, m_unmapped & ~err_pending_q, '0)

  // ---- master-side ready and response muxing
  always_comb begin
    m_ready     = m_unmapped & ~err_pending_q;
    m_rsp_valid = err_pending_q;
    for (int unsigned i = 0; i < NM; i++) begin
      m_rsp[i] = '{rdata: '0, resp: RESP_DECERR};
    end
    for (int unsigned s = 0; s < NS; s++) begin
      m_ready |= gnt[s] & {NM{s_ready[s]}};
      if (s_rsp_valid[s]) begin
        m_rsp_valid[owner_q[s]] = 1'b1;
        m_rsp[owner_q[s]]       = s_rsp[s];
      end
    end
  end

`ifndef SYNTHESIS
  // A master never sees two responses in the same cycle.
  for (genvar i = 0; i < NM; i++) begin : g_chk
    logic [NS:0] srcs;
    always_comb begin
      srcs[NS] = err_pending_q[i];
      for (int unsigned s = 0; s < NS; s++) srcs[s] = s_rsp_valid[s] && owner_q[s] == i;
    end
    `ASSERT(a_single_rsp, $onehot0(srcs))
  end
`endif
endmodule
