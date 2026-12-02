// Testbench wrapper for mini_soc_top: flattens the struct/array ports into
// plain signals that cocotb can drive (m0_*, m1_* for the two external
// masters, dma_* for the DMA engine).
module mini_soc_tb_top
  import soc_pkg::*;
(
  input  logic        clk,
  input  logic        rst_n,

  input  logic        m0_req_valid,
  output logic        m0_req_ready,
  input  logic [31:0] m0_addr,
  input  logic [31:0] m0_wdata,
  input  logic [3:0]  m0_strb,
  input  logic        m0_write,
  output logic        m0_rsp_valid,
  output logic [31:0] m0_rdata,
  output logic [1:0]  m0_resp,

  input  logic        m1_req_valid,
  output logic        m1_req_ready,
  input  logic [31:0] m1_addr,
  input  logic [31:0] m1_wdata,
  input  logic [3:0]  m1_strb,
  input  logic        m1_write,
  output logic        m1_rsp_valid,
  output logic [31:0] m1_rdata,
  output logic [1:0]  m1_resp,

  input  logic [3:0]  sram_stall,

  input  logic        dma_start,
  input  logic [31:0] dma_src,
  input  logic [31:0] dma_dst,
  input  logic [15:0] dma_num_words,
  output logic        dma_busy,
  output logic        dma_done,
  output logic        dma_error,
  output logic [2:0]  dma_state
);
  logic [1:0]  ext_req_valid, ext_req_ready, ext_rsp_valid;
  req_t        ext_req [2];
  rsp_t        ext_rsp [2];
  dma_cfg_t    dma_cfg;
  dma_status_t dma_status;

  assign ext_req_valid = {m1_req_valid, m0_req_valid};
  assign ext_req[0]    = '{addr: m0_addr, wdata: m0_wdata, strb: m0_strb, write: m0_write};
  assign ext_req[1]    = '{addr: m1_addr, wdata: m1_wdata, strb: m1_strb, write: m1_write};
  assign m0_req_ready  = ext_req_ready[0];
  assign m1_req_ready  = ext_req_ready[1];
  assign m0_rsp_valid  = ext_rsp_valid[0];
  assign m1_rsp_valid  = ext_rsp_valid[1];
  assign m0_rdata      = ext_rsp[0].rdata;
  assign m1_rdata      = ext_rsp[1].rdata;
  assign m0_resp       = ext_rsp[0].resp;
  assign m1_resp       = ext_rsp[1].resp;

  assign dma_cfg   = '{src: dma_src, dst: dma_dst, num_words: dma_num_words};
  assign dma_busy  = dma_status.busy;
  assign dma_done  = dma_status.done;
  assign dma_error = dma_status.error;
  assign dma_state = dma_status.state;

  mini_soc_top #(.NUM_EXT(2)) u_soc (
    .clk, .rst_n,
    .ext_req_valid, .ext_req_ready, .ext_req, .ext_rsp_valid, .ext_rsp,
    .sram_stall,
    .dma_start, .dma_cfg, .dma_status
  );
endmodule
