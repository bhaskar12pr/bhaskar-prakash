// AXI4-Lite timer peripheral. The register map is specified in
// regs/soc_timer.rdl (SystemRDL); the testbench checks this RTL against it.
//
//   0x00 ID       RO   constant 0x50C0_0001
//   0x04 CTRL     RW   [0] EN, [1] IRQ_EN
//   0x08 SCRATCH  RW   32-bit scratch register
//   0x0C COMPARE  RW   counter compare value (reset 0x100)
//   0x10 COUNT    RO   counts while EN=1; wraps to 0 when COUNT == COMPARE
//   0x14 STATUS   W1C  [0] MATCH, set by hardware on compare match
//
// irq = STATUS.MATCH & CTRL.IRQ_EN. Unmapped addresses respond with SLVERR.
`timescale 1ns/1ps
module axil_timer #(
    parameter ADDR_W = 8
) (
    input  wire              clk,
    input  wire              rst_n,
    // AXI4-Lite slave
    input  wire [ADDR_W-1:0] s_axil_awaddr,
    input  wire [2:0]        s_axil_awprot,
    input  wire              s_axil_awvalid,
    output wire              s_axil_awready,
    input  wire [31:0]       s_axil_wdata,
    input  wire [3:0]        s_axil_wstrb,
    input  wire              s_axil_wvalid,
    output wire              s_axil_wready,
    output reg  [1:0]        s_axil_bresp,
    output reg               s_axil_bvalid,
    input  wire              s_axil_bready,
    input  wire [ADDR_W-1:0] s_axil_araddr,
    input  wire [2:0]        s_axil_arprot,
    input  wire              s_axil_arvalid,
    output wire              s_axil_arready,
    output reg  [31:0]       s_axil_rdata,
    output reg  [1:0]        s_axil_rresp,
    output reg               s_axil_rvalid,
    input  wire              s_axil_rready,
    // interrupt
    output wire              irq
);
    localparam [31:0] ID_VALUE = 32'h50C0_0001;
    localparam [1:0]  OKAY = 2'b00, SLVERR = 2'b10;

    localparam [ADDR_W-1:0] A_ID      = 8'h00,
                            A_CTRL    = 8'h04,
                            A_SCRATCH = 8'h08,
                            A_COMPARE = 8'h0C,
                            A_COUNT   = 8'h10,
                            A_STATUS  = 8'h14;

    // ---------------------------------------------------------------- regs
    reg        ctrl_en;
    reg        ctrl_irq_en;
    reg [31:0] scratch;
    reg [31:0] compare;
    reg [31:0] count;
    reg        status_match;

    assign irq = status_match & ctrl_irq_en;

    function [31:0] apply_strb(input [31:0] old_v, input [31:0] new_v, input [3:0] strb);
        integer i;
        begin
            for (i = 0; i < 4; i = i + 1)
                apply_strb[i*8 +: 8] = strb[i] ? new_v[i*8 +: 8] : old_v[i*8 +: 8];
        end
    endfunction

    function addr_valid(input [ADDR_W-1:0] a);
        begin
            case (a)
                A_ID, A_CTRL, A_SCRATCH, A_COMPARE, A_COUNT, A_STATUS: addr_valid = 1'b1;
                default: addr_valid = 1'b0;
            endcase
        end
    endfunction

    // AXI allows unaligned AxADDR (byte lanes come from WSTRB), so decode
    // on the 32-bit word address.
    /* verilator lint_off UNUSEDSIGNAL */
    function [ADDR_W-1:0] word_addr(input [ADDR_W-1:0] a);
        word_addr = {a[ADDR_W-1:2], 2'b00};
    endfunction
    /* verilator lint_on UNUSEDSIGNAL */

    // ----------------------------------------------------- write channel
    reg              aw_got, w_got;
    reg [ADDR_W-1:0] awaddr_q;
    reg [31:0]       wdata_q;
    reg [3:0]        wstrb_q;

    assign s_axil_awready = !aw_got && !s_axil_bvalid;
    assign s_axil_wready  = !w_got  && !s_axil_bvalid;

    wire wr_fire = aw_got && w_got && !s_axil_bvalid;
    wire match   = ctrl_en && (count == compare);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            aw_got        <= 1'b0;
            w_got         <= 1'b0;
            awaddr_q      <= {ADDR_W{1'b0}};
            wdata_q       <= 32'd0;
            wstrb_q       <= 4'd0;
            s_axil_bvalid <= 1'b0;
            s_axil_bresp  <= OKAY;
            ctrl_en       <= 1'b0;
            ctrl_irq_en   <= 1'b0;
            scratch       <= 32'd0;
            compare       <= 32'h0000_0100;
            count         <= 32'd0;
            status_match  <= 1'b0;
        end else begin
            if (s_axil_awvalid && s_axil_awready) begin
                aw_got   <= 1'b1;
                awaddr_q <= word_addr(s_axil_awaddr);
            end
            if (s_axil_wvalid && s_axil_wready) begin
                w_got   <= 1'b1;
                wdata_q <= s_axil_wdata;
                wstrb_q <= s_axil_wstrb;
            end
            if (s_axil_bvalid && s_axil_bready)
                s_axil_bvalid <= 1'b0;

            // timer
            if (ctrl_en)
                count <= match ? 32'd0 : count + 1'b1;

            // register writes (software)
            if (wr_fire) begin
                aw_got        <= 1'b0;
                w_got         <= 1'b0;
                s_axil_bvalid <= 1'b1;
                s_axil_bresp  <= addr_valid(awaddr_q) ? OKAY : SLVERR;
                case (awaddr_q)
                    A_CTRL: if (wstrb_q[0]) begin
                        ctrl_en     <= wdata_q[0];
                        ctrl_irq_en <= wdata_q[1];
                    end
                    A_SCRATCH: scratch <= apply_strb(scratch, wdata_q, wstrb_q);
                    A_COMPARE: compare <= apply_strb(compare, wdata_q, wstrb_q);
                    A_STATUS:  if (wstrb_q[0] && wdata_q[0]) status_match <= 1'b0;
                    default: ; // ID / COUNT are read-only, writes ignored
                endcase
            end

            // hardware set has priority over software clear
            if (match)
                status_match <= 1'b1;
        end
    end

    // ------------------------------------------------------ read channel
    reg [31:0] rd_mux;
    always @* begin
        case (word_addr(s_axil_araddr))
            A_ID:      rd_mux = ID_VALUE;
            A_CTRL:    rd_mux = {30'd0, ctrl_irq_en, ctrl_en};
            A_SCRATCH: rd_mux = scratch;
            A_COMPARE: rd_mux = compare;
            A_COUNT:   rd_mux = count;
            A_STATUS:  rd_mux = {31'd0, status_match};
            default:   rd_mux = 32'd0;
        endcase
    end

    assign s_axil_arready = !s_axil_rvalid;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s_axil_rvalid <= 1'b0;
            s_axil_rdata  <= 32'd0;
            s_axil_rresp  <= OKAY;
        end else if (s_axil_arvalid && s_axil_arready) begin
            s_axil_rvalid <= 1'b1;
            s_axil_rdata  <= rd_mux;
            s_axil_rresp  <= addr_valid(word_addr(s_axil_araddr)) ? OKAY : SLVERR;
        end else if (s_axil_rvalid && s_axil_rready) begin
            s_axil_rvalid <= 1'b0;
        end
    end

    // AxPROT is accepted but not used by this peripheral.
    wire unused_ok = &{1'b0, s_axil_awprot, s_axil_arprot};
endmodule
