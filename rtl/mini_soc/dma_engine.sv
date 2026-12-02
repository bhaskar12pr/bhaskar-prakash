`include "soc_defines.svh"

// Memory-to-memory copy engine: reads cfg.num_words words from cfg.src and
// writes them to cfg.dst, one bus transaction at a time.
module dma_engine
  import soc_pkg::*;
(
  input  logic         clk,
  input  logic         rst_n,
  input  logic         start,
  input  dma_cfg_t     cfg,
  output dma_status_t  status,
  simple_bus_if.master bus
);
  dma_state_e  state_q, state_d;
  dma_cfg_t    cfg_q;
  logic [15:0] idx_q, idx_d;
  data_t       buf_q, buf_d;

  wire req_fire = bus.req_valid && bus.req_ready;
  wire rsp_err  = bus.rsp_valid && bus.rsp.resp != RESP_OKAY;

  always_comb begin
    state_d = state_q;
    idx_d   = idx_q;
    buf_d   = buf_q;

    bus.req_valid = 1'b0;
    bus.req       = '0;

    case (state_q)
      DMA_IDLE, DMA_DONE, DMA_ERROR: begin
        if (start) begin
          idx_d   = '0;
          state_d = (cfg.num_words == 0) ? DMA_DONE : DMA_RD_REQ;
        end else if (state_q != DMA_IDLE) begin
          state_d = DMA_IDLE;
        end
      end
      DMA_RD_REQ: begin
        bus.req_valid  = 1'b1;
        bus.req.addr   = cfg_q.src + addr_t'({idx_q, 2'b00});
        bus.req.write  = 1'b0;
        if (req_fire) state_d = DMA_RD_WAIT;
      end
      DMA_RD_WAIT: begin
        if (bus.rsp_valid) begin
          buf_d   = bus.rsp.rdata;
          state_d = rsp_err ? DMA_ERROR : DMA_WR_REQ;
        end
      end
      DMA_WR_REQ: begin
        bus.req_valid  = 1'b1;
        bus.req.addr   = cfg_q.dst + addr_t'({idx_q, 2'b00});
        bus.req.wdata  = buf_q;
        bus.req.strb   = '1;
        bus.req.write  = 1'b1;
        if (req_fire) state_d = DMA_WR_WAIT;
      end
      DMA_WR_WAIT: begin
        if (bus.rsp_valid) begin
          idx_d   = idx_q + 1'b1;
          state_d = rsp_err                      ? DMA_ERROR :
                    (idx_q + 1'b1 == cfg_q.num_words) ? DMA_DONE  : DMA_RD_REQ;
        end
      end
      default: state_d = DMA_IDLE;
    endcase
  end

  `FF(state_q, state_d, DMA_IDLE)
  `FF(idx_q,   idx_d,   '0)
  `FF(buf_q,   buf_d,   '0)

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n)                                                     cfg_q <= '0;
    else if (start && state_q inside {DMA_IDLE, DMA_DONE, DMA_ERROR}) cfg_q <= cfg;
  end

  assign status = '{
    busy:  !(state_q inside {DMA_IDLE, DMA_DONE, DMA_ERROR}),
    done:  state_q == DMA_DONE,
    error: state_q == DMA_ERROR,
    state: state_q
  };

`ifndef SYNTHESIS
  `ASSERT(a_idx_in_range, status.busy |-> idx_q < cfg_q.num_words)
`endif
endmodule
