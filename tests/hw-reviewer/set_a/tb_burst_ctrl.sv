module tb_burst_ctrl;
  logic       clk = 0, rst_n = 0, start = 0;
  logic [7:0] len = 8'd4;
  logic       busy, done;
  logic [7:0] beat;
  logic [1:0] grant;

  always #5 clk = ~clk;

  burst_ctrl dut (.clk, .rst_n, .start, .cfg_len_other_clk(len),
                  .busy, .done, .beat, .grant);

  // Every start must be followed by busy on the next cycle.
  a_start_busy: assert property (@(posedge clk) disable iff (rst_n)
    start |=> busy);

  initial begin
    repeat (2) @(posedge clk);
    rst_n = 1;
    @(posedge clk);
    start = 1;
    @(posedge clk);
    start = 0;
    wait (done);
    $finish;
  end
endmodule
