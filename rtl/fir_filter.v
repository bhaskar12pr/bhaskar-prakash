// 4-tap FIR filter with signed coefficients.
//   y[n] = C0*x[n] + C1*x[n-1] + C2*x[n-2] + C3*x[n-3]
// The delay line only advances on in_valid; out_valid follows in_valid by
// one clock.
`timescale 1ns/1ps
module fir_filter #(
    parameter IN_W   = 8,
    parameter COEF_W = 8,
    parameter OUT_W  = 18,
    parameter signed [COEF_W-1:0] C0 = 1,
    parameter signed [COEF_W-1:0] C1 = 3,
    parameter signed [COEF_W-1:0] C2 = 3,
    parameter signed [COEF_W-1:0] C3 = 1
) (
    input  wire                     clk,
    input  wire                     rst_n,
    input  wire                     in_valid,
    input  wire signed [IN_W-1:0]   in_data,
    output reg                      out_valid,
    output reg  signed [OUT_W-1:0]  out_data
);
    reg signed [IN_W-1:0] x1, x2, x3;

    wire signed [OUT_W-1:0] acc = in_data * C0 + x1 * C1 + x2 * C2 + x3 * C3;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            x1        <= {IN_W{1'b0}};
            x2        <= {IN_W{1'b0}};
            x3        <= {IN_W{1'b0}};
            out_valid <= 1'b0;
            out_data  <= {OUT_W{1'b0}};
        end else begin
            out_valid <= in_valid;
            if (in_valid) begin
                x1       <= in_data;
                x2       <= x1;
                x3       <= x2;
                out_data <= acc;
            end
        end
    end
endmodule
