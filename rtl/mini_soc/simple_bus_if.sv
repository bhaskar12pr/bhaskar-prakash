`include "soc_defines.svh"

// Request/response bus. One outstanding request per master: the master holds
// req_valid and req stable until req_ready, then waits for a one-cycle
// rsp_valid pulse.
interface simple_bus_if
  import soc_pkg::*;
(
  input logic clk,
  input logic rst_n
);
  logic req_valid;
  logic req_ready;
  req_t req;
  logic rsp_valid;
  rsp_t rsp;

  modport master  (output req_valid, req, input  req_ready, rsp_valid, rsp);
  modport slave   (input  req_valid, req, output req_ready, rsp_valid, rsp);
  modport monitor (input  req_valid, req, req_ready, rsp_valid, rsp);

`ifndef SYNTHESIS
  // Protocol checks travel with the interface.
  `ASSERT(a_req_stable, req_valid && !req_ready |=> req_valid && $stable(req))
  `ASSERT(a_no_x_valid, !$isunknown(req_valid))
`endif
endinterface
