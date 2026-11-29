// Synchronous FIFO, first-word-fall-through (FWFT).
//  * rd_data shows the head entry whenever empty == 0.
//  * A write is accepted when wr_en && !full; a read pops when rd_en && !empty.
//  * DEPTH must be a power of two.
`timescale 1ns/1ps
module sync_fifo #(
    parameter DATA_W = 8,
    parameter DEPTH  = 16
) (
    input  wire                     clk,
    input  wire                     rst_n,
    // write side
    input  wire                     wr_en,
    input  wire [DATA_W-1:0]        wr_data,
    output wire                     full,
    // read side
    input  wire                     rd_en,
    output wire [DATA_W-1:0]        rd_data,
    output wire                     empty,
    // occupancy
    output wire [$clog2(DEPTH):0]   count
);
    localparam AW = $clog2(DEPTH);
    localparam [AW:0] FULL_CNT = DEPTH;

    reg [DATA_W-1:0] mem [0:DEPTH-1];
    reg [AW-1:0]     wr_ptr;
    reg [AW-1:0]     rd_ptr;
    reg [AW:0]       cnt;

    wire do_wr = wr_en && !full;
    wire do_rd = rd_en && !empty;

    assign full    = (cnt == FULL_CNT);
    assign empty   = (cnt == {(AW+1){1'b0}});
    assign count   = cnt;
    assign rd_data = mem[rd_ptr];

    always @(posedge clk) begin
        if (do_wr)
            mem[wr_ptr] <= wr_data;
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= {AW{1'b0}};
            rd_ptr <= {AW{1'b0}};
            cnt    <= {(AW+1){1'b0}};
        end else begin
            if (do_wr) wr_ptr <= wr_ptr + 1'b1;
            if (do_rd) rd_ptr <= rd_ptr + 1'b1;
            case ({do_wr, do_rd})
                2'b10:   cnt <= cnt + 1'b1;
                2'b01:   cnt <= cnt - 1'b1;
                default: cnt <= cnt;
            endcase
        end
    end
endmodule
