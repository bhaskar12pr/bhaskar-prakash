// Tracks free buffers. A buffer may be taken only while one is available.
module credit_pool #(
  parameter int unsigned DEPTH = 16
) (
  input  logic clk,
  input  logic rst_n,        // released synchronously to clk
  input  logic take,
  input  logic give,
  input  logic flush_async,  // level from another clock domain, held for many cycles
  output logic available
);

  logic [$clog2(DEPTH)-1:0] free_cnt;
  logic                     flush_meta, flush_sync;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) {flush_sync, flush_meta} <= 2'b00;
    else        {flush_sync, flush_meta} <= {flush_meta, flush_async};
  end

  assign available = (free_cnt != 0) && !flush_sync;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n)
      free_cnt <= DEPTH;
    else if (flush_sync)
      free_cnt <= DEPTH;
    else
      case ({take && available, give})
        2'b10:   free_cnt <= free_cnt - 1'b1;
        2'b01:   free_cnt <= free_cnt + 1'b1;
        default: free_cnt <= free_cnt;
      endcase
  end

endmodule
