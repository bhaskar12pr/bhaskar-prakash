module burst_ctrl (
  input  logic       clk,
  input  logic       rst_n,
  input  logic       start,
  input  logic [7:0] cfg_len_other_clk,  // from the cfg_clk domain, may change at any time
  output logic       busy,
  output logic       done,
  output logic [7:0] beat,
  output logic [1:0] grant
);

  typedef enum logic [1:0] {IDLE, RUN, FINISH} state_t;
  state_t state, next_state;

  logic [7:0] len_q;
  logic [3:0] count;
  logic       last_d, last_q;

  always_ff @(posedge clk)
    len_q <= cfg_len_other_clk;

  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      state <= IDLE;
      count <= '0;
    end else begin
      state <= next_state;
      count <= (state == RUN) ? count + 1'b1 : '0;
    end
  end

  assign last_d = (state == RUN) && (count == len_q);

  always_ff @(posedge clk) begin
    last_q = last_d;
    done   = last_q;
  end

  always_comb begin
    next_state = state;
    case (state)
      IDLE:    if (start) next_state = RUN;
      RUN:     if (last_d) next_state = FINISH;
      FINISH:  next_state = IDLE;
      default: next_state = IDLE;
    endcase
  end

  always_comb begin
    case (state)
      IDLE: grant = 2'b00;
      RUN:  grant = 2'b01;
    endcase
  end

  assign busy = (state != IDLE);
  assign beat = {4'b0, count};

endmodule
