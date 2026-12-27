module uart_regs (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        sel,
  input  logic        wr,
  input  logic [3:0]  addr,
  input  logic [31:0] wdata,
  output logic [31:0] rdata,
  input  logic        tx_full,
  input  logic        rx_empty,
  input  logic [7:0]  rx_data,
  output logic        rx_pop,
  output logic        tx_push,
  output logic [7:0]  tx_data,
  output logic        enable
);

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n)
      enable <= 1'b0;
    else if (sel && wr && addr == 4'h0)
      enable <= wdata[0];
  end

  assign tx_push = sel && wr && addr == 4'h8 && !tx_full;
  assign tx_data = wdata[7:0];
  assign rx_pop  = sel && !wr && addr == 4'h8 && !rx_empty;

  always_comb begin
    rdata = '0;
    case (addr)
      4'h0:    rdata = {31'b0, enable};
      4'h4:    rdata = {30'b0, rx_empty, tx_full};
      4'h8:    rdata = {24'b0, rx_data};
      default: rdata = '0;
    endcase
  end

endmodule
