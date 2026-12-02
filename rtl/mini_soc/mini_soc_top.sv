`include "soc_defines.svh"

// Mini SoC: NUM_EXT external masters + 1 DMA engine -> crossbar -> 4 SRAMs.
module mini_soc_top
  import soc_pkg::*;
#(
  parameter int unsigned NUM_EXT    = 2,
  parameter int unsigned SRAM_DEPTH = 1024
) (
  input  logic        clk,
  input  logic        rst_n,
  // external masters (flattened for the testbench)
  input  logic [NUM_EXT-1:0] ext_req_valid,
  output logic [NUM_EXT-1:0] ext_req_ready,
  input  req_t               ext_req       [NUM_EXT],
  output logic [NUM_EXT-1:0] ext_rsp_valid,
  output rsp_t               ext_rsp       [NUM_EXT],
  // per-SRAM backpressure (tie to 0 for a free-running system)
  input  logic [NUM_SLAVES-1:0] sram_stall,
  // DMA control
  input  logic        dma_start,
  input  dma_cfg_t    dma_cfg,
  output dma_status_t dma_status
);
  localparam int unsigned NM = NUM_EXT + 1;

  simple_bus_if m_bus [NM]         (.clk(clk), .rst_n(rst_n));
  simple_bus_if s_bus [NUM_SLAVES] (.clk(clk), .rst_n(rst_n));

  for (genvar i = 0; i < NUM_EXT; i++) begin : g_ext
    assign m_bus[i].req_valid = ext_req_valid[i];
    assign m_bus[i].req       = ext_req[i];
    assign ext_req_ready[i]   = m_bus[i].req_ready;
    assign ext_rsp_valid[i]   = m_bus[i].rsp_valid;
    assign ext_rsp[i]         = m_bus[i].rsp;
  end

  dma_engine u_dma (
    .clk    (clk),
    .rst_n  (rst_n),
    .start  (dma_start),
    .cfg    (dma_cfg),
    .status (dma_status),
    .bus    (m_bus[NUM_EXT])
  );

  bus_xbar #(.NM(NM)) u_xbar (
    .clk   (clk),
    .rst_n (rst_n),
    .m_if  (m_bus),
    .s_if  (s_bus)
  );

  for (genvar s = 0; s < NUM_SLAVES; s++) begin : g_sram
    sram_slave #(
      .DEPTH   (SRAM_DEPTH),
      .LATENCY (SLAVE_LATENCY[s])
    ) u_sram (
      .clk   (clk),
      .rst_n (rst_n),
      .stall (sram_stall[s]),
      .bus   (s_bus[s])
    );
  end
endmodule
