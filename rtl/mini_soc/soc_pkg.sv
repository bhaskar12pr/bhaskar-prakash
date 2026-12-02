// Types, address map and helpers shared by the mini SoC.
package soc_pkg;

  parameter int unsigned ADDR_W     = 32;
  parameter int unsigned DATA_W     = 32;
  parameter int unsigned STRB_W     = DATA_W / 8;
  parameter int unsigned NUM_SLAVES = 4;

  typedef logic [ADDR_W-1:0] addr_t;
  typedef logic [DATA_W-1:0] data_t;
  typedef logic [STRB_W-1:0] strb_t;

  typedef enum logic [1:0] {
    RESP_OKAY   = 2'b00,
    RESP_EXOKAY = 2'b01,
    RESP_SLVERR = 2'b10,
    RESP_DECERR = 2'b11
  } resp_e;

  typedef struct packed {
    addr_t addr;
    data_t wdata;
    strb_t strb;
    logic  write;
  } req_t;

  typedef struct packed {
    data_t rdata;
    resp_e resp;
  } rsp_t;

  typedef struct packed {
    addr_t base;
    addr_t mask;   // address bits that select within the region
  } addr_rule_t;

  // Slave 0..3: 4 KiB SRAMs at 0x0000_0000, 0x1000_0000, 0x2000_0000, 0x3000_0000
  localparam addr_rule_t ADDR_MAP [NUM_SLAVES] = '{
    '{base: 32'h0000_0000, mask: 32'h0000_0FFF},
    '{base: 32'h1000_0000, mask: 32'h0000_0FFF},
    '{base: 32'h2000_0000, mask: 32'h0000_0FFF},
    '{base: 32'h3000_0000, mask: 32'h0000_0FFF}
  };

  // Per-slave SRAM read latency in cycles.
  localparam int unsigned SLAVE_LATENCY [NUM_SLAVES] = '{1, 2, 3, 5};

  // DMA configuration and status.
  typedef struct packed {
    addr_t       src;
    addr_t       dst;
    logic [15:0] num_words;
  } dma_cfg_t;

  typedef enum logic [2:0] {
    DMA_IDLE,
    DMA_RD_REQ,
    DMA_RD_WAIT,
    DMA_WR_REQ,
    DMA_WR_WAIT,
    DMA_DONE,
    DMA_ERROR
  } dma_state_e;

  typedef struct packed {
    logic       busy;
    logic       done;
    logic       error;
    dma_state_e state;
  } dma_status_t;

  // Returns the slave index for an address, or NUM_SLAVES if unmapped.
  function automatic int unsigned decode_addr(addr_t addr);
    for (int unsigned s = 0; s < NUM_SLAVES; s++) begin
      if ((addr & ~ADDR_MAP[s].mask) == ADDR_MAP[s].base) return s;
    end
    return NUM_SLAVES;
  endfunction

endpackage
