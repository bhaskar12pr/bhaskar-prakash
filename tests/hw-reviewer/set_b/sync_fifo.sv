// First-word fall-through FIFO, 16 entries. rdata is valid only while !empty.
// Writes while full and reads while empty are ignored.
module sync_fifo #(
  parameter int unsigned WIDTH = 8
) (
  input  logic             clk,
  input  logic             rst_n,  // released synchronously to clk by the reset controller
  input  logic             push,
  input  logic [WIDTH-1:0] wdata,
  output logic             full,
  input  logic             pop,
  output logic [WIDTH-1:0] rdata,
  output logic             empty
);

  logic [WIDTH-1:0] mem [16];
  logic [4:0]       wptr, rptr;
  logic             do_push, do_pop;

  assign empty   = (wptr == rptr);
  assign full    = (wptr[4] != rptr[4]) && (wptr[3:0] == rptr[3:0]);
  assign do_push = push && !full;
  assign do_pop  = pop && !empty;
  assign rdata   = mem[rptr[3:0]];

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      wptr <= '0;
      rptr <= '0;
    end else begin
      if (do_push) wptr <= wptr + 5'd1;
      if (do_pop)  rptr <= rptr + 5'd1;
    end
  end

  always_ff @(posedge clk) begin
    if (do_push) mem[wptr[3:0]] <= wdata;
  end

endmodule
