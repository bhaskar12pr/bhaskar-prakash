// One-entry valid/ready pipeline register. Adds a signed sample and an
// unsigned offset, then halves the sum, keeping its sign.
module stream_stage (
  input  logic              clk,
  input  logic              rst_n,   // released synchronously to clk
  input  logic              in_valid,
  output logic              in_ready,
  input  logic signed [7:0] in_sample,
  input  logic        [7:0] in_offset,
  output logic              out_valid,
  input  logic              out_ready,
  output logic signed [9:0] out_data
);

  assign in_ready = !out_valid || out_ready;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      out_valid <= 1'b0;
      out_data  <= '0;
    end else if (in_valid) begin
      out_valid <= 1'b1;
      out_data  <= (in_sample + in_offset) >>> 1;
    end else if (out_ready) begin
      out_valid <= 1'b0;
    end
  end

endmodule
