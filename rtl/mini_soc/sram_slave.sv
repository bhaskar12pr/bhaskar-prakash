`include "soc_defines.svh"

// Single-port SRAM slave with byte strobes and configurable response latency.
module sram_slave
  import soc_pkg::*;
#(
  parameter int unsigned DEPTH   = 1024,   // words
  parameter int unsigned LATENCY = 1       // cycles from accept to response
) (
  input logic         clk,
  input logic         rst_n,
  input logic         stall,     // backpressure: refuse new requests while high
  simple_bus_if.slave bus
);
  localparam int unsigned IW = $clog2(DEPTH);
  localparam int unsigned CW = $clog2(LATENCY + 1);

  data_t          mem [DEPTH];
  logic           busy_q;
  logic [CW-1:0]  cnt_q;
  rsp_t           rsp_q;

  wire              accept = bus.req_valid && bus.req_ready;
  wire [IW-1:0]     idx    = bus.req.addr[IW+1:2];

  assign bus.req_ready = !busy_q && !stall;
  assign bus.rsp_valid = busy_q && (cnt_q == CW'(LATENCY - 1));
  assign bus.rsp       = rsp_q;

  always_ff @(posedge clk) begin
    if (accept && bus.req.write) begin
      for (int unsigned b = 0; b < STRB_W; b++) begin
        if (bus.req.strb[b]) mem[idx][8*b +: 8] <= bus.req.wdata[8*b +: 8];
      end
    end
  end

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      busy_q <= 1'b0;
      cnt_q  <= '0;
      rsp_q  <= '0;
    end else if (accept) begin
      busy_q <= 1'b1;
      cnt_q  <= '0;
      rsp_q  <= '{rdata: bus.req.write ? '0 : mem[idx], resp: RESP_OKAY};
    end else if (bus.rsp_valid) begin
      busy_q <= 1'b0;
    end else if (busy_q) begin
      cnt_q  <= cnt_q + 1'b1;
    end
  end

  if (LATENCY < 1) begin : g_bad_latency
    $error("sram_slave: LATENCY must be >= 1");
  end
  if ((DEPTH & (DEPTH - 1)) != 0) begin : g_bad_depth
    $error("sram_slave: DEPTH must be a power of two");
  end
endmodule
